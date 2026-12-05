"""The ATNF Pulsar Catalogue (Manchester et al. 2005).

psrcat.db holds one entry per pulsar: a line is a parameter, its value, then
an optional error and reference. A line that starts with "@" ends an entry,
"#" starts a comment. An error counts in units of the last digit of its value:
"RAJ 00:02:58.17 2" is 0.02 s, "F1 -4.48354E-13 5" is 5·10⁻¹⁸.

ATNF names each pulsar by its J name, and some also by a B name. The
atnf_simbad download resolves both names in SIMBAD. A pulsar takes the object
of its J name, else the object of its B name. SIMBAD also gives the short form
of a J name (J0537-69) to the pulsar of the full name (J0537-6910), and ATNF
can list another pulsar under that short form. So of two pulsars with one
object, the one whose J name has more declination digits keeps it. With equal
digits, no pulsar keeps it.

Licence: GPL v3 or later. Cite Manchester et al. 2005, AJ 129, 1993, and give
the URL https://www.atnf.csiro.au/research/pulsar/psrcat.
"""

import csv
import logging
import math
import re
import tarfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR, SOURCES_STARS_DIR

logger = logging.getLogger(__name__)

ATNF_FILE = (
    SOURCES_CATALOGUES_DIR / "stellar-remnants" / "atnf-psrcat" / "psrcat_pkg.tar.gz"
)
DB_MEMBER = "psrcat_tar/psrcat.db"
SIMBAD_FILE = SOURCES_STARS_DIR / "atnf-simbad" / "names.csv"
_END = "@"
_COMMENT = "#"
_NAME_KEYS = ("PSRJ", "PSRB", "TYPE")
# The declination digits of a J name: 2 in J0537-69, 4 in J0537-6910.
_DECLINATION = re.compile(r"J\d{4}[+-](?P<digits>\d+)")
# An error after a value. A reference never is a bare number.
_ERROR = re.compile(r"\d+(\.\d*)?")
# The reference of a type code or an association: "AXP[esy+20]".
_REFERENCE = re.compile(r"\[[^\]]*\]")
# A type code with this is uncertain.
UNCERTAIN = "(?)"
MJD_J2000 = 51544.5
DAYS_PER_YEAR = 365.25


def _last_digit(text: str) -> float:
    """The unit of the last digit of a number as written, sexagesimal fields
    included: 0.01 for "58.17", 1 for "09", 1e-18 for "-4.48354E-13"."""
    mantissa, _, exponent = text.upper().partition("E")
    last = mantissa.rsplit(":", 1)[-1]
    decimals = len(last.partition(".")[2])
    return 10.0 ** (-decimals + (int(exponent) if exponent else 0))


def sexagesimal(text: str) -> float:
    """The value of "±a:b:c" (any number of fields) in units of `a`."""
    sign = -1.0 if text.startswith("-") else 1.0
    parts = [float(part) for part in text.lstrip("+-").split(":")]
    return sign * sum(part / 60**at for at, part in enumerate(parts))


def julian_year(mjd: float) -> float:
    return 2000.0 + (mjd - MJD_J2000) / DAYS_PER_YEAR


@dataclass(frozen=True)
class Pulsar:
    """An ATNF entry: its J name, its B name, its type as published, and each
    other parameter's value, error and reference as published."""

    psrj: str
    psrb: str | None = None
    type: str | None = None
    values: dict[str, tuple[str, str | None, str | None]] = field(default_factory=dict)

    @property
    def names(self) -> tuple[str, ...]:
        """Its J name, then its B name."""
        return (self.psrj,) if self.psrb is None else (self.psrj, self.psrb)

    @property
    def precision(self) -> int:
        found = _DECLINATION.match(self.psrj)
        return 0 if found is None else len(found["digits"])

    @property
    def codes(self) -> frozenset[str]:
        """The certain codes of its type, without their references."""
        if self.type is None:
            return frozenset()
        codes = (code.strip() for code in _REFERENCE.sub("", self.type).split(","))
        return frozenset(code for code in codes if code and UNCERTAIN not in code)

    @property
    def associations(self) -> list[str]:
        """Its associations without their references: "GC:Terzan5"."""
        found = self.values.get("ASSOC")
        if found is None:
            return []
        return [_REFERENCE.sub("", part) for part in found[0].split(",") if part]

    def text(self, key: str) -> str | None:
        found = self.values.get(key)
        return None if found is None else found[0]

    def number(self, key: str) -> float | None:
        text = self.text(key)
        if text is None:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def reference(self, key: str) -> str | None:
        found = self.values.get(key)
        return None if found is None else found[2]

    def error(self, key: str) -> float | None:
        """The error of a value, in the value's units; a sexagesimal one in
        the units of its last field."""
        found = self.values.get(key)
        if found is None or found[1] is None:
            return None
        return float(found[1]) * _last_digit(found[0])

    def sexagesimal_error(self, key: str) -> float | None:
        """The error of a sexagesimal value in units of its third field, also
        when fewer are written: "+69:43 18" is 18′, 1080″."""
        error = self.error(key)
        if error is None:
            return None
        return error * 60 ** (3 - len(self.values[key][0].split(":")))

    def epoch(self, key: str) -> float | None:
        """An MJD parameter as a Julian year."""
        mjd = self.number(key)
        return None if mjd is None else julian_year(mjd)

    @property
    def period(self) -> tuple[float | None, float | None]:
        """P in s and its error, from P0 or F0."""
        if (p0 := self.number("P0")) is not None:
            return p0, self.error("P0")
        f0 = self.number("F0")
        if not f0:
            return None, None
        error = self.error("F0")
        return 1 / f0, None if error is None else error / f0**2

    @property
    def period_derivative(self) -> tuple[float | None, float | None]:
        """Ṗ and its error, from P1 or F0 and F1."""
        if (p1 := self.number("P1")) is not None:
            return p1, self.error("P1")
        f0, f1 = self.number("F0"), self.number("F1")
        if not f0 or f1 is None:
            return None, None
        error = self.error("F1")
        return -f1 / f0**2, None if error is None else error / f0**2

    @property
    def binary_period(self) -> float | None:
        """Pb in d, from PB or the orbital frequency FB0 (Hz)."""
        if (pb := self.number("PB")) is not None:
            return pb
        fb0 = self.number("FB0")
        return None if not fb0 else 1 / fb0 / 86400

    @property
    def eccentricity(self) -> float | None:
        """ECC, else that of the Laplace-Lagrange parameters of ELL1."""
        if (ecc := self.number("ECC")) is not None:
            return ecc
        eps1, eps2 = self.number("EPS1"), self.number("EPS2")
        return None if eps1 is None or eps2 is None else math.hypot(eps1, eps2)

    @property
    def binary(self) -> bool:
        return any(key in self.values for key in ("PB", "FB0", "BINARY"))


def parse_pulsars(text: str) -> list[Pulsar]:
    """The entries of a psrcat.db, in catalogue order. A parameter that comes
    twice keeps its first line."""
    pulsars: list[Pulsar] = []
    names: dict[str, str] = {}
    values: dict[str, tuple[str, str | None, str | None]] = {}
    for line in text.splitlines():
        if line.startswith(_COMMENT):
            continue
        if line.startswith(_END):
            if "PSRJ" in names:
                pulsars.append(
                    Pulsar(names["PSRJ"], names.get("PSRB"), names.get("TYPE"), values)
                )
            else:
                logger.warning("ATNF: an entry has no J name: %s", names)
            names, values = {}, {}
            continue
        words = line.split()
        if len(words) < 2:
            continue
        if words[0] in _NAME_KEYS:
            names.setdefault(words[0], words[1])
        else:
            rest = words[2:]
            error = rest.pop(0) if rest and _ERROR.fullmatch(rest[0]) else None
            values.setdefault(words[0], (words[1], error, rest[0] if rest else None))
    if names:
        logger.warning("ATNF: the last entry has no end line: %s", names)
    logger.info(
        "ATNF: %d pulsars, %d with a B name, %d with a type",
        len(pulsars),
        sum(pulsar.psrb is not None for pulsar in pulsars),
        sum(pulsar.type is not None for pulsar in pulsars),
    )
    return pulsars


def read_pulsars(path: Path = ATNF_FILE) -> list[Pulsar]:
    """The entries of psrcat.db in the ATNF package."""
    with tarfile.open(path) as archive:
        member = archive.extractfile(DB_MEMBER)
        if member is None:
            raise ValueError(f"{path}: {DB_MEMBER} is not a file")
        return parse_pulsars(member.read().decode())


def read_simbad(path: Path = SIMBAD_FILE) -> dict[str, int]:
    """The SIMBAD oid of each name that SIMBAD resolves."""
    with path.open(newline="") as fh:
        return {
            row["name"]: int(row["oid"]) for row in csv.DictReader(fh) if row["oid"]
        }


def simbad_objects(pulsars: list[Pulsar], resolved: dict[str, int]) -> dict[str, int]:
    """The SIMBAD oid of each pulsar that keeps one, by J name."""
    by_object: dict[int, list[Pulsar]] = defaultdict(list)
    for pulsar in pulsars:
        oids = [resolved[name] for name in pulsar.names if name in resolved]
        if not oids:
            continue
        if len(set(oids)) > 1:
            logger.info(
                "ATNF: SIMBAD gives %s the objects %s; the J name wins",
                pulsar.names,
                oids,
            )
        by_object[oids[0]].append(pulsar)
    found: dict[str, int] = {}
    shared: Counter[str] = Counter()
    for oid, sharing in sorted(by_object.items()):
        best = max(pulsar.precision for pulsar in sharing)
        kept = [pulsar for pulsar in sharing if pulsar.precision == best]
        if len(sharing) > 1:
            logger.info(
                "ATNF: SIMBAD %d is the object of %s; it keeps %s",
                oid,
                [pulsar.psrj for pulsar in sharing],
                kept[0].psrj if len(kept) == 1 else "none",
            )
            shared["lost"] += len(sharing) - (len(kept) == 1)
        if len(kept) == 1:
            found[kept[0].psrj] = oid
    logger.info(
        "ATNF: %d of %d pulsars keep a SIMBAD object, %d lose a shared one",
        len(found),
        len(pulsars),
        shared["lost"],
    )
    return found
