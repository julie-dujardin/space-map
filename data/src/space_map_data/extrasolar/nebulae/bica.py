"""The emission nebulae of the Magellanic Clouds and the Bridge (Bica et al.).

Bica et al. 2008, table 5, and Bica et al. 2020, table 2: the tables of the
clusters and associations of `clusters/bica.py`, read with its layouts, keys
and hosts. A row of a nebula type is read: a nebula with an embedded
association (NA) or cluster (NC), a nebula with neither (EN), and a nebula
decoupled from a cluster (DNC) or from an association (DNA). Bica et al. 2008
count these five as the emission nebulae (their table 2). That table calls
DNA a "decoupled cluster from nebula", but it counts DNA among the nebulae,
and its 92 rows pair with the 92 decoupled associations (DAN). The 2020
table has NA, NC and EN. A supernova remnant (SNR) of either table is left
out: the list holds candidates, and Bozzetto 2017 and Maggi 2019 mint the
confirmed remnants. Bica types a remnant apart from the nebula about it, so
a row and a remnant never join, by name or by position, whichever catalogue
comes first (`apart`).

Neither paper gives the kind of a nebula (2020: NA is "mostly HII regions"),
so a row has the generic class. Its extent is its major axis. 2008 gives the
position angle of the major axis, 2020 gives none. A Henize name
(LMC-N157A) is written in SIMBAD's spelling (LHA 120-N 157A), and a DEM name
with its spaces (DEM L 263), so that SIMBAD reaches the row. A DEM name
with no Cloud letter (DEM66 of 2020) takes its host's. No row gives a
distance: the host's applies (`distances.py`).

2020 supersedes 2008 for the SMC and the Bridge, and a superseded 2008 row
gives its 2020 row the names that 2020 lacks (`clusters/bica.read`). The
2020 pass comes first.

Licence: none stated. Cite Bica et al. 2008, MNRAS 389, 678 and Bica et al.
2020, AJ 159, 82.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from space_map_data.extrasolar.clusters import bica
from space_map_data.extrasolar.clusters.rows import LMC, SMC
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import (
    NEBULA,
    REMNANT,
    CrossId,
    NebulaMatcher,
)
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.tables import BICA_2008_NEBULAE, BICA_2020_NEBULAE

# deg. 2008 gives the RA to 1 s, which is 5″ at the Clouds; 2020 to 0.1 s.
POSITION_ERROR = 5.0 / 3600
HENIZE = {"LMC": "LHA 120", "SMC": "LHA 115"}
DEM_LETTER = {LMC: "L", SMC: "S"}
_HENIZE = re.compile(r"^(LMC|SMC)-N(\d+)(.*)$")
_DEM = re.compile(r"^DEM([LS]?)(\d.*)$")


def simbad_name(name: str, host: CrossId) -> str:
    """A Henize or DEM name in SIMBAD's spelling, else a name with a space
    before its number."""
    if found := _HENIZE.match(name):
        return f"{HENIZE[found[1]]}-N {found[2]}{found[3]}"
    if found := _DEM.match(name):
        return f"DEM {found[1] or DEM_LETTER[host]} {found[2]}"
    return bica.spaced(name)


@dataclass
class BicaNebulae(NebulaCatalogue):
    """The nebulae of the tables `paths`. With no `host`, a row's host is the
    Cloud whose centre is nearer. A row that shares a name with a row of the
    2020 table `updated_by` is left out; a row of the 2020 table takes the
    names of the rows of the 2008 tables `supersedes` (`bica.read`). 2008
    reads the tables of the cluster pass too, so that no key repeats one of
    theirs."""

    apart: frozenset[str] = frozenset({REMNANT})
    paths: Sequence[Path] = bica.PATHS_2008
    layout: bica.Layout = bica.LAYOUT_2008
    host: CrossId | None = None
    updated_by: Path | None = None
    supersedes: Sequence[Path] = ()

    def stage(self) -> Staged:
        entries = bica.read(
            self.paths,
            self.layout,
            dict.fromkeys(bica.NEBULAE, NEBULA),
            self.updated_by,
            self.supersedes,
        )
        hosts = (
            bica.nearer_cloud(entries.ra, entries.dec)
            if self.host is None
            else [self.host] * len(entries.keys)
        )
        return rows.staged(
            self.source,
            entries.keys,
            entries.ra,
            entries.dec,
            entries.major / 2 / 60,
            POSITION_ERROR,
            NEBULA,
            {
                "major_axis": entries.major * 60,
                "minor_axis": entries.minor * 60,
                "position_angle": entries.position_angle,
            },
            [
                [simbad_name(name, host) for name in names]
                for names, host in zip(entries.names, hosts, strict=True)
            ],
            hosts,
        )


def bica_2020(matcher: NebulaMatcher) -> BicaNebulae:
    return BicaNebulae(
        source=rows.source(BICA_2020_NEBULAE, "bica", "2020"),
        matcher=matcher,
        paths=(bica.PATH_2020,),
        layout=bica.LAYOUT_2020,
        host=SMC,
        supersedes=bica.PATHS_2008,
    )


def bica_2008(matcher: NebulaMatcher) -> BicaNebulae:
    return BicaNebulae(
        source=rows.source(BICA_2008_NEBULAE, "bica", "2008"),
        matcher=matcher,
        updated_by=bica.PATH_2020,
    )
