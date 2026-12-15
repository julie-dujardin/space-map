"""The ultraluminous X-ray source candidates of Walton et al. 2022.

The master table of Walton et al. 2022 (MNRAS 509, 1587) lists the ULX
candidates that 4XMM-DR10, 2SXPS and CSC2 give in the galaxies of
HyperLEDA, each with its host's PGC number, name, centre and distance. The
paper cleans them of the known contaminants: nuclei, foreground stars,
quasars, supernovae and the objects that NED and SIMBAD know. It gives no
clean subset: about a fifth are still unknown sources in front of or behind
the galaxy. So each row is a candidate (`class_basis`) of the class CLASS,
an object of unknown nature.

The hosts are a catalogue of values (`centres.Centres.rows`): a host claims
its PGC number, else the galaxy of its name, else the galaxy row within
HOST_RADIUS of its centre. After the galaxy passes, `settle` finds the
object that each host's claims reach in the run (`black_holes.hosts`). A
candidate whose host claims no galaxy row, or whose claims reach no object,
gives no row: the log counts both.

A candidate is one object with what its position matches within the
paper's own radius of its best position (RADII):
- a binary of the papers (`constants.stars.xray_papers`): the row claims it;
- else the nearest SIMBAD object of the star download: the row claims it,
  and mints when the run has no such object. A Galactic pulsar or a
  cataclysmic variable (CONTAMINANTS) is a source in front of the galaxy,
  which the paper's search of SIMBAD missed: the candidate gives no row.
Else the row mints the candidate at its best position. A binary or a SIMBAD
object is the claim of the nearest candidate only.

The host is the parent. The tree gives the candidate its host's distance
(`tree.GalaxyTreeExtension`). The paper's distance and luminosities stay in
the ULX table.
"""

import logging
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pa_csv
from scipy.spatial import KDTree

from space_map_data.constants.stars.class_basis import CANDIDATE
from space_map_data.constants.stars.compact_masses import PAPERS_CATALOGUE
from space_map_data.constants.stars.xray_papers import BINARIES
from space_map_data.download.cds import README, read_fixed_width
from space_map_data.download.providers.stars import simbad_stars
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import black_holes, rows
from space_map_data.extrasolar.galaxies.sources.black_holes import Claim, cross_id
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed
from space_map_data.extrasolar.galaxies.tree import PARENTS, Parents
from space_map_data.extrasolar.match import ULX_KIND
from space_map_data.extrasolar.tables import ULX_TABLE, WALTON_2022_ULX
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "black-holes" / WALTON_2022_ULX
SIMBAD_BASIC = simbad_stars.OUT_DIR / "basic.csv"
SOURCE = Source(
    name=WALTON_2022_ULX,
    catalogue=WALTON_2022_ULX,
    release="2022",
    home=ULX_TABLE,
    kind=ULX_KIND,
)
CLASS = "ultraluminous X-ray source"
# arcsec: the position match of a host without a galaxy of its PGC number or
# its name, as for the central black holes.
HOST_RADIUS = 5.0
# The catalogues of the best position, best first, as the paper orders them,
# with the paper's radius (arcsec) of a match to NED and SIMBAD at their
# typical position error.
CSC2, XMM, SWIFT = "csc2", "4xmm-dr10", "2sxps"
RADII = {CSC2: 3.0, XMM: 5.0, SWIFT: 10.0}


class Labels(NamedTuple):
    """The master table's labels of a catalogue's name, position error, peak
    luminosity (erg s⁻¹) and peak flux (erg s⁻¹ cm⁻²), and the factor that
    makes its position error a 1σ error on each axis."""

    name: str
    error: str
    luminosity: str
    flux: str
    sigma: float


# Walton labels each error "1 sigma". The catalogues state these
# conventions, and `sigma` converts each to 1σ on each axis.
# - CSC2 gives the 95% intervals along the axes of an ellipse. Walton's error
#   is their RMS over 1.96, so 1σ on each axis.
# - 4XMM-DR10's POSERR is the radial error √(σ_RA² + σ_Dec²).
# - 2SXPS's Err90 is the radial 90% radius of a Rayleigh distribution,
#   2.146σ. Walton's error is Err90 over 1.645 (checked on all 507 rows).
CATALOGUE_LABELS = {
    CSC2: Labels("CSC2Name", "ePosC", "LpeakCSC2", "FpeakCSC2", 1.0),
    XMM: Labels("4XMMName", "ePosX", "Lpeak4XMM", "Fpeak4XMM", 1 / math.sqrt(2)),
    SWIFT: Labels(
        "2SXPSNAME",
        "ePosS",
        "Lpeak2SXPS",
        "Fpeak2SXPS",
        1.6448536 / math.sqrt(-2 * math.log(0.1)),
    ),
}
# W m⁻² per erg s⁻¹ cm⁻².
W_PER_M2 = 1e-3
COLUMNS = {CSC2: "csc2", XMM: "4xmm", SWIFT: "2sxps"}
NAME_COLUMNS = {CSC2: "csc2_name", XMM: "xmm_name", SWIFT: "swift_name"}
# The flags of the earlier ULX catalogues that hold a source.
ARCHIVAL = ("CP02", "S04", "LB05", "LM05", "L11", "S11", "W11")
ARCHIVAL += ("G16", "E19", "B19", "K20", "I21")
MATCH_CODES = {
    "S-XResCode": "swift_xmm_match",
    "S-CResCode": "swift_chandra_match",
    "X-CResCode": "xmm_chandra_match",
}
# SIMBAD types of Milky Way objects: a pulsar, a cataclysmic variable.
CONTAMINANTS = frozenset({"Psr", "CV*"})
PC_PER_MPC = 1e6
EXAMPLES = 5


class Candidate(NamedTuple):
    """A row of the master table: its id (the name of its best position),
    its host and its values by ULX table column."""

    id: str
    pgc: int
    host: str
    host_ra: float
    host_dec: float
    ra: float
    dec: float
    radius: float
    values: dict


def read_master(directory: Path = DIRECTORY) -> list[Candidate]:
    """The candidates of the master table, best position first."""
    labels = [
        "PGC",
        "Name",
        "RAdeg",
        "DEdeg",
        "Dist",
        "r_Dist",
        "RABdeg",
        "DEBdeg",
        "NMissWULXObs",
        "FRDetMJD",
        *MATCH_CODES,
        *(f"FLAG{flag}" for flag in ARCHIVAL),
        *(
            label
            for given in CATALOGUE_LABELS.values()
            for label in (given.name, given.error, given.luminosity, given.flux)
        ),
    ]
    readme = (directory / README).read_text(encoding="latin-1")
    table = read_fixed_width(directory / "master.dat.gz", readme, labels)
    found = []
    for row in table.to_pylist():
        best = next(c for c, given in CATALOGUE_LABELS.items() if row[given.name])
        own = CATALOGUE_LABELS[best]
        found.append(
            Candidate(
                id=row[own.name],
                pgc=row["PGC"],
                host=row["Name"],
                host_ra=row["RAdeg"],
                host_dec=row["DEdeg"],
                ra=row["RABdeg"],
                dec=row["DEBdeg"],
                radius=RADII[best],
                values={
                    "class_basis": CANDIDATE,
                    "ra": row["RABdeg"],
                    "dec": row["DEBdeg"],
                    "position_error": _scaled(row[own.error], own.sigma),
                    "position_catalogue": best,
                    **{
                        NAME_COLUMNS[c]: row[given.name]
                        for c, given in CATALOGUE_LABELS.items()
                    },
                    **{
                        f"peak_luminosity_{COLUMNS[c]}": row[given.luminosity]
                        for c, given in CATALOGUE_LABELS.items()
                    },
                    **{
                        f"peak_flux_{COLUMNS[c]}": _scaled(row[given.flux], W_PER_M2)
                        for c, given in CATALOGUE_LABELS.items()
                    },
                    "paper_distance": row["Dist"] * PC_PER_MPC,
                    "distance_origin": row["r_Dist"],
                    "ulx_missions": row["NMissWULXObs"],
                    "first_detection": row["FRDetMJD"],
                    **{column: row[label] for label, column in MATCH_CODES.items()},
                    "archival_catalogues": [f for f in ARCHIVAL if row[f"FLAG{f}"]],
                },
            )
        )
    return found


def _scaled(value: float | None, factor: float) -> float | None:
    return None if value is None else value * factor


class Near(NamedTuple):
    """What a candidate is: a binary of the papers, a SIMBAD object or a
    contaminant, by its claim."""

    claim: Claim
    contaminant: bool = False


# A place that a candidate can be: its claim, ra, dec (deg) and whether it is
# a contaminant.
type Place = tuple[Claim, float, float, bool]


def nearest(
    candidates: list[Candidate],
    places: list[Place],
) -> dict[int, Near]:
    """The nearest of `places` (claim, ra, dec, contaminant) within each
    candidate's radius, by candidate index. A place is the nearest
    candidate's only."""
    if not candidates or not places:
        return {}
    tree = KDTree(
        unit_vectors(
            np.array([p[1] for p in places], float),
            np.array([p[2] for p in places], float),
        )
    )
    points = unit_vectors(
        np.array([c.ra for c in candidates], float),
        np.array([c.dec for c in candidates], float),
    )
    widest = max(c.radius for c in candidates)
    chord = 2 * math.sin(math.radians(widest / 3600) / 2)
    pairs = []
    for at, near in enumerate(tree.query_ball_point(points, chord)):
        for other in near:
            gap = float(np.linalg.norm(points[at] - tree.data[other]))
            apart = math.degrees(2 * math.asin(gap / 2)) * 3600
            if apart <= candidates[at].radius:
                pairs.append((apart, at, other))
    found: dict[int, Near] = {}
    taken: set[int] = set()
    for apart, at, other in sorted(pairs):
        if at in found or other in taken:
            continue
        claim, _, _, contaminant = places[other]
        found[at] = Near(claim, contaminant)
        taken.add(other)
    return found


def paper_places() -> list[Place]:
    """The binaries of the papers, by their catalogue id."""
    return [((*PAPERS_CATALOGUE, b.name), b.ra, b.dec, False) for b in BINARIES]


def simbad_places(path: Path = SIMBAD_BASIC) -> list[Place]:
    """The objects of the SIMBAD star download, by oid, CONTAMINANTS marked."""
    table = pa_csv.read_csv(
        path,
        convert_options=pa_csv.ConvertOptions(
            include_columns=["oid", "otype", "ra", "dec"],
            column_types={"oid": pa.string(), "otype": pa.string()},
        ),
    )
    table = table.filter(pc.and_(table["ra"].is_valid(), table["dec"].is_valid()))
    return [
        ((*SIMBAD_OID, oid), ra, dec, otype in CONTAMINANTS)
        for oid, otype, ra, dec in zip(
            *(table[name].to_pylist() for name in ("oid", "otype", "ra", "dec"))
        )
    ]


@dataclass
class Ulxs:
    """The pass of the candidates. `batches` finds the galaxy rows that the
    hosts claim, and `settle`, after the galaxy passes, gives the rows."""

    centres: Centres
    read: Callable[[], list[Candidate]] = read_master
    simbad: Callable[[], list[Place]] = simbad_places
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    counts: Counter = field(default_factory=Counter)
    _candidates: list[Candidate] = field(default_factory=list)
    # The claims of each host by PGC number, and its centre.
    _hosts: dict[int, tuple[list[Claim], float, float]] = field(default_factory=dict)
    _parents: list[Parents] = field(default_factory=list)

    def _read(self) -> list[Candidate]:
        if not self._candidates:
            self._candidates = self.read()
        return self._candidates

    def names(self) -> pa.Array:
        return pa.array(sorted({c.host for c in self._read()}), pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        """No rows: `settle` gives them. Finds the claims of the hosts."""
        first: dict[int, Candidate] = {}
        for found in self._read():
            first.setdefault(found.pgc, found)
        listed = list(first.values())
        claimed = self.centres.rows(
            self.source,
            idents,
            Listed(
                ids=[str(h.pgc) for h in listed],
                ra=np.array([h.host_ra for h in listed]),
                dec=np.array([h.host_dec for h in listed]),
                values={},
                names=[[h.host] for h in listed],
                pgc=np.array([h.pgc for h in listed], np.int64),
            ),
            HOST_RADIUS,
            twins=True,
        )
        given = dict(
            zip(claimed["catalogue_id"].to_pylist(), claimed["claims"].to_pylist())
        )
        for host in listed:
            if str(host.pgc) in given:
                claims = [tuple(c.values()) for c in given[str(host.pgc)]]
                self._hosts[host.pgc] = (claims, host.host_ra, host.host_dec)
        return []

    def settle(self, run: IngestRun) -> list[pa.Table]:
        """The rows of the candidates whose hosts reach an object of the
        run, and their parents."""
        candidates = self._read()
        pgcs = sorted(self._hosts)
        keys, names = black_holes.hosts(
            run,
            [self._hosts[p][0] for p in pgcs],
            np.array([self._hosts[p][1] for p in pgcs]),
            np.array([self._hosts[p][2] for p in pgcs]),
        )
        host_of = {p: names[k] for p, k in zip(pgcs, keys.tolist()) if k}
        counts = self.counts
        counts["candidates"] = len(candidates)
        counts["hosts"] = len({c.pgc for c in candidates})
        counts["hosts that claim no galaxy row"] = len(
            {c.pgc for c in candidates} - set(self._hosts)
        )
        counts["hosts whose claims reach no object"] = len(self._hosts) - len(host_of)
        papers = nearest(candidates, paper_places())
        rest = [at for at in range(len(candidates)) if at not in papers]
        simbad = nearest([candidates[at] for at in rest], self.simbad())
        near = papers | {rest[at]: found for at, found in simbad.items()}
        found: list[dict] = []
        links: list[dict] = []
        left: dict[str, list[str]] = {"no host": [], "contaminant": []}
        for at, candidate in enumerate(candidates):
            if candidate.pgc not in host_of:
                left["no host"].append(candidate.id)
                continue
            match = near.get(at)
            if match is not None and match.contaminant:
                left["contaminant"].append(candidate.id)
                continue
            claims = [] if match is None else [cross_id(match.claim)]
            if match is not None:
                kind = "binary of the papers" if at in papers else "SIMBAD object"
                counts[f"one object with a {kind}"] += 1
            found.append(
                {
                    "catalogue_id": candidate.id,
                    "mint": True,
                    "match_ra": candidate.ra,
                    "match_dec": candidate.dec,
                    "claims": claims,
                    "name": candidate.id,
                    "class": CLASS,
                    **candidate.values,
                }
            )
            links.append(
                {
                    "child": cross_id((SOURCE.catalogue, SOURCE.release, candidate.id)),
                    "parent": cross_id(host_of[candidate.pgc]),
                }
            )
        counts["rows"] = len(found)
        counts["left out: host not in the run"] = len(left["no host"])
        counts["left out: a Milky Way object of SIMBAD"] = len(left["contaminant"])
        self._parents = [
            Parents("ULX hosts", pa.Table.from_pylist(links, schema=PARENTS))
        ]
        logger.info(
            "ULX candidates: %s; Milky Way objects%s",
            ", ".join(f"{name} {n:,}" for name, n in sorted(counts.items())),
            _examples(left["contaminant"]),
        )
        first_row = found[0] if found else {"catalogue_id": None}
        columns = {name: [row[name] for row in found] for name in first_row}
        return [rows.staged(self.source, columns, None, None)]

    def parents(self) -> list[Parents]:
        return self._parents


def _examples(ids: list[str]) -> str:
    return f" ({', '.join(ids[:EXAMPLES])})" if ids else ""
