"""The Catalog and Atlas of the Local Volume Galaxies (LVG) as a galaxy source.

The LVG (Karachentsev, Makarov & Kaisina 2013, updated live) lists the
galaxies within about 11 Mpc. Table 1 gives the position, the Holmberg
diameter and axis ratio, the 2MASS Ks magnitude, the morphology, the adopted
heliocentric velocity and the adopted distance with its method. Where 2MASS
has no Ks, the catalogue estimates it from B and the type, and flags it
(`ks_estimated`). Table 2 gives the inclination and the mean B surface
brightness within the diameter. Table 4 lists the measured
velocities with their errors, and table 6 the measured distance moduli with
their errors. The adopted value of table 1 is the row of table 4 or 6 with
the same value and method.

A galaxy's parent is its main disturber (table 2) when its tidal index Θ1 is
positive, which marks it a member of that galaxy's group (Sect. 3), unless
the galaxy is the more luminous of the two in K. The satellite is the less
luminous one.

A distance by the Hubble law (`h`, `h'`, `h#`, `H`) is no measurement, so it is
left out: the galaxy's own velocity gives that candidate. Where table 6 gives
no error, the error is the typical one of the method
(`distance.TYPICAL_ERRORS`). The row of table 6 also gives the reference.

Its row of the Milky Way is the galaxy list's Milky Way, so it is left out.

The diameter is measured by eye at the Holmberg isophote, about 26.5 B
mag/arcsec² (Sect. 3, column 3). For a dwarf fainter than that isophote at its
centre it "rather corresponds to the exponential scale" (same column), and
the faint dwarf spheroidals' were estimated at a level much fainter than the
isophote (Sect. 6, on Fig. 9). Such a diameter is `below-holmberg`. Table 2's
mean surface brightness within the diameter marks it when fainter than 26.5,
the paper's own cut (Sect. 4): a diameter at the isophote encloses a brighter
mean.

The tables are byte-aligned up to the dwarf class. After it some rows have
one or two more characters, so the velocity, the distance and the method are
read as the last fields of a row.

Licence: none stated; the site asks for no credit. Cite Karachentsev et al.
2013 (AJ 145, 101).
"""

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.places import Namesakes
from space_map_data.extrasolar.galaxies.tree import (
    HELIOCENTRIC,
    Parents,
    parent_links,
)
from space_map_data.extrasolar.match import GALAXY_KIND
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST
from space_map_data.extrasolar.tables import LVG, REDSHIFT_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "lvg"
SOURCE = Source(
    name=LVG,
    catalogue="lvg",
    release="name",
    home=REDSHIFT_TABLE,
    matcher=rows.MATCHER,
    kind=GALAXY_KIND,
)
# The catalogue's methods of a distance (table 6, note 1), as
# `measured_distance_method` names them. `mem` is the distance of the group,
# `NAM` a numerical action model of the velocities, `txt` a guess from the
# texture of the image.
METHODS = {
    "TRGB": distance.TRGB,
    "Cep": distance.CEPHEID,
    "geom": "geometric",
    "SN": distance.SUPERNOVA,
    "SBF": distance.SBF,
    "mem": distance.MEMBERSHIP,
    "TF": distance.TULLY_FISHER,
    "BTF": distance.BARYONIC_TULLY_FISHER,
    "FP": distance.FUNDAMENTAL_PLANE,
    "BS": distance.BRIGHTEST_STARS,
    "CMD": "cmd",
    "HB": "horizontal-branch",
    "RR": "rr-lyrae",
    "PNLF": "pnlf",
    "NAM": distance.NUMERICAL_ACTION,
    "txt": distance.TEXTURE,
    "spec": "spectroscopic",
    "spectroscopic": "spectroscopic",
}
HUBBLE_LAW = frozenset({"h", "h'", "h#", "H"})
# The Holmberg isophote in B (mag/arcsec²).
HOLMBERG_ISOPHOTE = 26.5
# The catalogue's row of the Milky Way, which is the galaxy list's.
MILKY_WAY_NAME = "Milky Way"
# The revised Hubble type of each numerical type (de Vaucouleurs et al. 1991).
HUBBLE_TYPES = {
    -5: "E",
    -4: "E+",
    -3: "S0-",
    -2: "S0",
    -1: "S0+",
    0: "S0/a",
    1: "Sa",
    2: "Sab",
    3: "Sb",
    4: "Sbc",
    5: "Sc",
    6: "Scd",
    7: "Sd",
    8: "Sdm",
    9: "Sm",
    10: "Im",
}


def data_lines(path: Path) -> list[str]:
    """The rows of a table file: the lines after its last dashed line."""
    lines = path.read_text(encoding="latin-1").split("\n")
    last = max(at for at, line in enumerate(lines) if line.startswith("-----"))
    return [line for line in lines[last + 1 :] if line.strip()]


def _number(text: str) -> float:
    text = text.strip()
    return float(text) if text else math.nan


class Galaxy(NamedTuple):
    name: str
    ra: float
    dec: float
    diameter: float
    axis_ratio: float
    ks: float
    ks_estimated: bool
    hubble_type: int | None
    dwarf_class: str
    velocity: float
    distance: float
    method: str


def parse_main(line: str) -> Galaxy:
    """A row of table 1."""
    sign = -1 if line[27] == "-" else 1
    hours = int(line[19:21]) + int(line[21:23]) / 60 + float(line[23:27]) / 3600
    degrees = int(line[28:30]) + int(line[30:32]) / 60 + int(line[32:34]) / 3600
    tail = line[100:].split()
    velocity = (
        float(tail[-3])
        if len(tail) >= 3 and tail[-3].lstrip("-").isdigit()
        else math.nan
    )
    hubble = line[91:93].strip()
    return Galaxy(
        name=line[0:18].strip(),
        ra=15 * hours,
        dec=sign * degrees,
        diameter=_number(line[35:41]),
        axis_ratio=_number(line[42:46]),
        ks=_number(line[72:77]),
        ks_estimated=line[77] == "*",
        hubble_type=int(hubble) if hubble else None,
        dwarf_class=line[94:99].strip(),
        velocity=velocity,
        distance=float(tail[-2]),
        method=tail[-1],
    )


def morphology(galaxy: Galaxy) -> str | None:
    """The dwarf class, else the revised Hubble type."""
    if galaxy.dwarf_class:
        return galaxy.dwarf_class
    if galaxy.hubble_type is None:
        return None
    return HUBBLE_TYPES.get(galaxy.hubble_type)


class Measured(NamedTuple):
    modulus: float
    error: float
    method: str | None
    reference: str | None


def _measured(galaxy: Galaxy, moduli: list[tuple[float, float, str, str]]) -> Measured:
    """The adopted distance modulus, its error, its method and its reference.
    The row of table 6 with the method and the closest modulus gives the
    modulus, its error and its reference."""
    if galaxy.method in HUBBLE_LAW or not galaxy.distance > 0:
        return Measured(math.nan, math.nan, None, None)
    method = METHODS.get(galaxy.method)
    if method is None:
        raise ValueError(f"LVG {galaxy.name}: unknown distance method {galaxy.method}")
    adopted = 5 * math.log10(galaxy.distance) + 25
    same = [(m, e, r) for m, e, n, r in moduli if n.lower() == galaxy.method.lower()]
    # Dis has two decimals in Mpc.
    tolerance = 0.02 + 5 / math.log(10) * 0.005 / galaxy.distance
    near = [
        (abs(m - adopted), m, e, r) for m, e, r in same if abs(m - adopted) <= tolerance
    ]
    modulus, error, reference = min(near)[1:] if near else (adopted, math.nan, None)
    if math.isnan(error):
        error = distance.typical_modulus_error(method)
    return Measured(modulus, error, method, reference or None)


@dataclass
class Lvg:
    """The galaxies of the catalogue."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    namesakes: Namesakes = field(default_factory=Namesakes)
    _galaxies: list[Galaxy] = field(default_factory=list)

    def _read(self) -> list[Galaxy]:
        if not self._galaxies:
            every = [
                parse_main(line)
                for line in data_lines(self.directory / "lvg_table1.dat")
            ]
            self._galaxies = [g for g in every if g.name != MILKY_WAY_NAME]
            logger.info(
                "LVG: %d galaxies; the Milky Way's row is the galaxy list's",
                len(self._galaxies),
            )
        return self._galaxies

    def names(self) -> pa.Array:
        return pa.array([galaxy.name for galaxy in self._read()], pa.string())

    def _centres(self) -> tuple[np.ndarray, np.ndarray]:
        found = self._read()
        return np.array([g.ra for g in found]), np.array([g.dec for g in found])

    def _tables(self) -> tuple[dict, dict, dict, dict]:
        """Table 2's inclination and mean surface brightness, and the
        velocities and distance moduli of tables 4 and 6, by name."""
        table2 = data_lines(self.directory / "lvg_table2.dat")
        inclination = {line[0:18].strip(): _number(line[41:43]) for line in table2}
        surface = {line[0:18].strip(): _number(line[59:63]) for line in table2}
        velocities: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for line in data_lines(self.directory / "lvg_table4.dat"):
            velocities[line[0:18].strip()].append(
                (_number(line[19:24]), _number(line[24:27]))
            )
        moduli: dict[str, list[tuple[float, float, str, str]]] = defaultdict(list)
        for line in data_lines(self.directory / "lvg_table6.dat"):
            # One method runs past its field, so the row splits into words.
            words = line[30:].split()
            moduli[line[0:18].strip()].append(
                (
                    _number(line[19:24]),
                    _number(line[25:29]),
                    words[0],
                    words[-1] if len(words) > 1 else "",
                )
            )
        return inclination, surface, velocities, moduli

    def staged(self) -> pa.Table:
        found = self._read()
        inclination, surface, velocities, moduli = self._tables()
        measured = [_measured(g, moduli.get(g.name, [])) for g in found]
        hubble = sum(g.method in HUBBLE_LAW for g in found)
        logger.info("LVG: %d distances by the Hubble law left out", hubble)
        velocity = np.array([g.velocity for g in found])
        # The error of the measured velocity that table 1 adopts.
        velocity_error = np.array(
            [
                min(
                    (e for v, e in velocities.get(g.name, []) if v == g.velocity),
                    default=math.nan,
                )
                for g in found
            ]
        )
        diameter = np.array([g.diameter for g in found])
        faint = (
            np.array([surface.get(g.name, math.nan) for g in found]) > HOLMBERG_ISOPHOTE
        )
        definition = np.where(faint, rows.BELOW_HOLMBERG, rows.HOLMBERG)
        logger.info(
            "LVG: %d diameters fainter than the Holmberg isophote",
            int(faint.sum()),
        )
        axis_ratio = np.array([g.axis_ratio for g in found])
        ra, dec = self._centres()
        z = rows.redshift(velocity)
        return rows.staged(
            self.source,
            {
                "catalogue_id": [g.name for g in found],
                "mint": np.ones(len(found), bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(len(found), rows.MATCH_ERROR),
                # Half the diameter in arcsec.
                "match_size": 30 * diameter,
                "match_z": z,
                "match_axis_ratio": axis_ratio,
                "class": [rows.GALAXY_CLASS] * len(found),
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_error": rows.redshift(velocity_error),
                "z_frame": [None if np.isnan(v) else HELIOCENTRIC for v in velocity],
                "distance_modulus": [m.modulus for m in measured],
                "distance_modulus_error": [m.error for m in measured],
                "measured_distance_method": [m.method for m in measured],
                "measured_distance_reference": [m.reference for m in measured],
                "ks_mag": [g.ks for g in found],
                "ks_estimated": [
                    None if math.isnan(g.ks) else g.ks_estimated for g in found
                ],
                **rows.diameter(diameter, definition),
                "axis_ratio": axis_ratio,
                "inclination": [inclination.get(g.name, math.nan) for g in found],
                "morphological_type": [morphology(g) for g in found],
            },
            [[g.name] for g in found],
            [g.name for g in found],
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        return [self.namesakes.finish(self.source, self.staged(), idents)]

    def parents(self) -> list[Parents]:
        """Each satellite's main disturber, among the galaxies of the source
        and the Milky Way."""
        names = {g.name for g in self._read()}
        found = [
            (
                line[0:18].strip(),
                _number(line[64:69]),
                _number(line[88:92]),
                line[93:116].strip(),
            )
            for line in data_lines(self.directory / "lvg_table2.dat")
        ]
        luminosity = {name: lum for name, lum, _, _ in found}
        hosts: dict[tuple[str, str], tuple[list[str], list[str]]] = {
            (self.source.catalogue, self.source.release): ([], []),
            (GALAXY_LIST.catalogue, GALAXY_LIST.release): ([], []),
        }
        outside, brighter = 0, 0
        for name, own, theta, host in found:
            if name not in names or not theta > 0 or not host:
                continue
            if host == MILKY_WAY_NAME:
                end, parent = (GALAXY_LIST.catalogue, GALAXY_LIST.release), MILKY_WAY
            elif host not in names:
                outside += 1
                continue
            elif own >= luminosity.get(host, math.nan):
                brighter += 1
                continue
            else:
                end, parent = (self.source.catalogue, self.source.release), host
            hosts[end][0].append(name)
            hosts[end][1].append(parent)
        logger.info(
            "LVG: %d galaxies with a positive tidal index take no parent; %d main"
            " disturbers are no galaxy of the catalogue, %d are fainter in K than"
            " their galaxy",
            outside + brighter,
            outside,
            brighter,
        )
        links = pa.concat_tables(
            parent_links((self.source.catalogue, self.source.release), c, end, p)
            for end, (c, p) in hosts.items()
        )
        return [Parents("LVG main disturbers", links)]
