"""The Local Volume Database (Pace 2025, v1.1.1) as a galaxy source.

`comb_all.csv` joins the tables of the database. A row is a galaxy when
`confirmed_galaxy` is 1: the dwarfs, two rows of its `candidate` table and
the big galaxies of its `misc` table. Its other candidates and its star
clusters are left out. Its row of the Milky Way is the galaxy list's Milky
Way, so it is left out too.

A row gives its position, its systemic velocity (heliocentric), its distance
modulus with the method and the reference, its V magnitude and its shape: the
half-light radius along the major axis, the ellipticity and the position
angle. Its `host` names the galaxy that it orbits: a row of the database, or
the Milky Way. A dwarf gives its table as `dwarf_sample`, one of
LVDB_DWARF_SAMPLES, and its absolute V (`M_V`) as `absolute_v_mag`. The rows
of `misc`, the large galaxies, give neither.

A row with no method takes the method of its reference
(`REFERENCE_METHODS`), else `measured`. A distance with no error takes the
typical error of its method (`distance.TYPICAL_ERRORS`).

Licence: CC0. Cite Pace 2025 (OJAp 8, 142) and link the repository.
"""

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies.families import LVDB_DWARF_SAMPLES
from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.places import Namesakes
from space_map_data.extrasolar.galaxies.tree import (
    HELIOCENTRIC,
    Parents,
    parent_links,
)
from space_map_data.extrasolar.match import GALAXY_KIND
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST
from space_map_data.extrasolar.tables import LVDB, REDSHIFT_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "lvdb" / "comb_all.csv"
SOURCE = Source(
    name=LVDB,
    catalogue="lvdb",
    release="key",
    home=REDSHIFT_TABLE,
    matcher=rows.MATCHER,
    kind=GALAXY_KIND,
)
# The key of the database's Milky Way.
MILKY_WAY_KEY = "mw"
# The database's methods of a distance, as `measured_distance_method` names
# them. `host` is the distance of the host galaxy.
RR_LYRAE = "rr-lyrae"
METHODS = {
    "trgb": distance.TRGB,
    "sbf": distance.SBF,
    "tf": distance.TULLY_FISHER,
    "btf": distance.BARYONIC_TULLY_FISHER,
    "rrl": RR_LYRAE,
    "hb": "horizontal-branch",
    "cmd": "cmd",
    "bs": distance.BRIGHTEST_STARS,
    "sn": distance.SUPERNOVA,
    "nam": distance.NUMERICAL_ACTION,
    "host": distance.HOST,
}
# The method of a reference (`ref_distance`) for the rows with no method: the
# method that the paper's title names. Two come from the abstract: Jacobs et
# al. 2009 measure TRGB distances, Pietrzynski et al. 2019 eclipsing binaries.
REFERENCE_METHODS = {
    "Anand2021AJ....162...80A": distance.TRGB,
    "Boettcher2013AJ....146...94B": RR_LYRAE,
    "Cioni2000A&A...359..601C": distance.TRGB,
    "Garofalo2025A&A...695A..88G": RR_LYRAE,
    "Hargis2020ApJ...888...31H": distance.TRGB,
    "Jacobs2009AJ....138..332J": distance.TRGB,
    "Karachentsev2018ApJ...858...62K": distance.TRGB,
    "Karczmarek2015AJ....150...90K": RR_LYRAE,
    "MartinezVazquez2015MNRAS.454.1509M": RR_LYRAE,
    "MartinezVazquez2019MNRAS.490.2183M": RR_LYRAE,
    "MartinezVazquez2021AJ....162..253M": RR_LYRAE,
    "Medina2018ApJ...855...43M": RR_LYRAE,
    "Muller2018A&A...615A..96M": distance.TRGB,
    "Muller2019A&A...629L...2M": distance.TRGB,
    "Pietrzynski2019Natur.567..200P": "eclipsing-binary",
    "Savino2022ApJ...938..101S": RR_LYRAE,
    "Tonry2001ApJ...546..681T": distance.SBF,
    "Vivas2020ApJS..247...35V": RR_LYRAE,
    "Yan2025ApJ...986...54Y": distance.TRGB,
}


def method_of(method: str, reference: str) -> str:
    """The method of a row: its own, else its reference's, else `measured`."""
    if method:
        return METHODS[method]
    return REFERENCE_METHODS.get(reference, distance.MEASURED)


def _float(text: str) -> float:
    return float(text) if text else np.nan


@dataclass
class Lvdb:
    """The galaxies of the database."""

    path: Path = PATH
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    namesakes: Namesakes = field(default_factory=Namesakes)
    _rows: list[dict[str, str]] = field(default_factory=list)
    _all: dict[str, dict[str, str]] = field(default_factory=dict)
    _parents: list[Parents] = field(default_factory=list)

    def _read(self) -> list[dict[str, str]]:
        if not self._rows:
            with self.path.open(newline="") as file:
                every = list(csv.DictReader(file))
            self._all = {row["key"]: row for row in every}
            confirmed = [row for row in every if row["confirmed_galaxy"] == "1"]
            self._rows = [row for row in confirmed if row["key"] != MILKY_WAY_KEY]
            logger.info(
                "LVDB: %d of %d rows are confirmed galaxies; the Milky Way's row"
                " is the galaxy list's",
                len(self._rows),
                len(every),
            )
        return self._rows

    def _hosts(self) -> list[str]:
        """The hosts that are no row of the source, by key."""
        kept = {row["key"] for row in self._read()}
        hosts = {row["host"] for row in self._read()} - kept - {"", MILKY_WAY_KEY}
        return sorted(hosts)

    def names(self) -> pa.Array:
        found = [row["name"] for row in self._read()]
        found += [self._all[key]["name"] for key in self._hosts() if key in self._all]
        return pa.array(found, pa.string())

    def _centres(self) -> tuple[np.ndarray, np.ndarray]:
        found = self._read()
        return (
            np.array([float(row["ra"]) for row in found]),
            np.array([float(row["dec"]) for row in found]),
        )

    def staged(self) -> pa.Table:
        found = self._read()

        def column(name: str) -> np.ndarray:
            return np.array([_float(row[name]) for row in found])

        ra, dec = self._centres()
        velocity, half_light = column("vlos_systemic"), column("rhalf")
        z = rows.redshift(velocity)
        axis_ratio = 1 - column("ellipticity")
        given = [row["distance_measurement_method"] for row in found]
        unknown = sorted(set(given) - set(METHODS) - {""})
        if unknown:
            raise ValueError(f"LVDB: unknown distance methods {unknown}")
        modulus = column("distance_modulus")
        known = np.isfinite(modulus)
        references = [
            row["ref_distance"] or None if k else None for row, k in zip(found, known)
        ]
        methods = [
            method_of(m, r or "") if k else None
            for m, r, k in zip(given, references, known)
        ]
        error = rows.modulus_error(
            column("distance_modulus_em"), column("distance_modulus_ep")
        )
        dwarf = np.array([row["table"] in LVDB_DWARF_SAMPLES for row in found])
        typical = np.array([distance.typical_modulus_error(m) for m in methods])
        return rows.staged(
            self.source,
            {
                "catalogue_id": [row["key"] for row in found],
                "mint": np.ones(len(found), bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(len(found), rows.MATCH_ERROR),
                # Twice r_half in arcsec. SIMBAD's SMC centre is 1.01 r_half away.
                "match_size": 120 * half_light,
                "match_z": z,
                "match_axis_ratio": axis_ratio,
                "match_position_angle": column("position_angle"),
                "class": [rows.GALAXY_CLASS] * len(found),
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_error": rows.redshift(
                    rows.modulus_error(
                        column("vlos_systemic_em"), column("vlos_systemic_ep")
                    )
                ),
                "z_frame": [None if np.isnan(v) else HELIOCENTRIC for v in velocity],
                "distance_modulus": modulus,
                "distance_modulus_error": np.where(np.isnan(error), typical, error),
                "measured_distance_method": methods,
                "measured_distance_reference": references,
                "v_mag": column("apparent_magnitude_v"),
                "v_mag_error": rows.modulus_error(
                    column("apparent_magnitude_v_em"),
                    column("apparent_magnitude_v_ep"),
                ),
                **rows.diameter(2 * half_light, rows.HALF_LIGHT),
                "axis_ratio": axis_ratio,
                "position_angle": column("position_angle"),
                "dwarf_sample": [
                    row["table"] if d else None for row, d in zip(found, dwarf)
                ],
                "absolute_v_mag": np.where(dwarf, column("M_V"), np.nan),
            },
            [[row["name"]] for row in found],
            [row["name"] for row in found],
        )

    def batches(self, idents: Idents) -> list[pa.Table]:
        table = self.namesakes.finish(self.source, self.staged(), idents)
        self._parents = [self._host_links(idents)]
        return [table]

    def _host_links(self, idents: Idents) -> Parents:
        """Each row's host: a row of the source, the Milky Way, or the SIMBAD
        object of a host that is no row."""
        kept = {row["key"] for row in self._read()}
        others = [key for key in self._hosts() if key in self._all]
        oids, _ = idents.objects(
            pa.array(
                [[self._all[key]["name"]] for key in others], pa.list_(pa.string())
            )
        )
        oid_of = {key: str(oid) for key, oid in zip(others, oids.tolist()) if oid}
        for key in sorted(set(self._hosts()) - set(oid_of)):
            logger.warning("LVDB: host %s is no row and has no SIMBAD object", key)
        by_catalogue: dict[tuple[str, str], tuple[list[str], list[str]]] = {
            (SOURCE.catalogue, SOURCE.release): ([], []),
            (GALAXY_LIST.catalogue, GALAXY_LIST.release): ([], []),
            SIMBAD_OID: ([], []),
        }
        for row in self._read():
            host = row["host"]
            if host == MILKY_WAY_KEY:
                end, parent = (GALAXY_LIST.catalogue, GALAXY_LIST.release), MILKY_WAY
            elif host in kept:
                end, parent = (SOURCE.catalogue, SOURCE.release), host
            elif host in oid_of:
                end, parent = SIMBAD_OID, oid_of[host]
            else:
                continue
            children, parents = by_catalogue[end]
            children.append(row["key"])
            parents.append(parent)
        links = pa.concat_tables(
            parent_links((SOURCE.catalogue, SOURCE.release), children, end, parents)
            for end, (children, parents) in by_catalogue.items()
        )
        return Parents("LVDB hosts", links)

    def parents(self) -> list[Parents]:
        return self._parents
