"""HASH, the Hong Kong/AAO/Strasbourg H-alpha planetary nebula database (V/163).

`pnmain.dat` is fixed-width, one row per object of the database, keyed by
its HASH id. The rows of status true (T), likely (L) and possible (P) are
planetary nebulae: true ones are confirmed, the others candidates. HASH
calls a row of status `a` a post-AGB star or pre-PN and one of `b` a
possible pre-PN: these are protoplanetary nebulae. A symbiotic star (`Sy*`)
or candidate (`Sy?`) is a symbiotic nebula: HASH lists the bipolar nebulae
of symbiotic binaries (M 2-9, Hen 2-104) there. `a` and `Sy*` are
confirmed, `b` and `Sy?` candidates. The other statuses are objects that
HASH rejects as PNe, and are left out. SIMBAD files most protoplanetary and
symbiotic nebulae under their star (`pA*`, `Sy*`), which a nebula never
links: that would put the nebula on the star's ID. So only those that SIMBAD
types as nebulae link it. A row of the Galaxy, the LMC or the SMC is read;
the six rows of other galaxies (NGC 6822, IC 10, Fornax) wait for their
hosts. The host of an LMC or SMC row is that Cloud.

HASH compiles its sizes, position angles, morphologies and H-alpha fluxes
from other works, and names the work of each value (`r_MajDiam`, `r_EPA`,
`r_MorphMainCl`, `r_logFHa`). A value is read only where that reference is
a bibcode, and its reference column holds it: Frew 2016, Parker 2006, Acker
1992 and the rest. That credit is HASH's claim, kept as HASH states it: Frew
2016 compiled most of its own axes (`planetary.py` reads none of them as a
size), yet an axis pair HASH credits to it stays credited to it. Parker,
Bojičić & Frew 2016 (§1, §7) state that HASH measures its own diameters and
morphologies. So an axis pair or a morphology with no reference and no
reference table is HASH's own, and its reference is that paper. The paper
claims no position angles or fluxes of its own, so those need a reference. A
value with the key of a person or of an amateur group (`FrenchAmateurs`, the
`DSHPNe` table) is left out. The position angle needs the axes. A flux that
Frew et al. 2013 could not correct for [N II] (`noNII`) is H-alpha and [N II]
together, so it is left out. One that is confused with a nearby object
(`conf`) is kept and marked.

Licence: none stated. Cite Parker, Bojičić & Frew 2016, J. Phys. Conf. Ser.
728, 032008, and acknowledge "This research has made use of the HASH PN
database at hashpn.space".
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters.rows import LMC, SMC
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import (
    PLANETARY,
    PROTOPLANETARY,
    SYMBIOTIC,
)
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged, field_of
from space_map_data.extrasolar.tables import HASH

logger = logging.getLogger(__name__)

PATH = rows.DIRECTORY / "hash" / "pnmain.dat"
SOURCE = rows.source(HASH, "hash", "v163")
# The class, status and HASH's word of each status code that is read.
STATUS = {
    "T": (PLANETARY, "confirmed", "true"),
    "L": (PLANETARY, "candidate", "likely"),
    "P": (PLANETARY, "candidate", "possible"),
    "a": (PROTOPLANETARY, "confirmed", "post-AGB or pre-PN"),
    "b": (PROTOPLANETARY, "candidate", "possible pre-PN"),
    "Sy*": (SYMBIOTIC, "confirmed", "symbiotic star"),
    "Sy?": (SYMBIOTIC, "candidate", "possible symbiotic star"),
}
HOSTS = {"Galaxy": None, "LMC": LMC, "SMC": SMC}
# deg. HASH's positions are measured on the survey images.
POSITION_ERROR = 1.0 / 3600
_BIBCODE = re.compile(r"^\d{4}[A-Za-z&.][A-Za-z&.\d]{13}[A-Z.]$")
# Parker, Bojičić & Frew 2016: the reference of HASH's own values.
PARKER_2016 = "2016JPhCS.728c2008P"
# Frew et al. 2013's flags of a flux: no [N II] correction, and confused with
# a nearby object.
BLENDED, CONFUSED = "noNII", "conf"


def cited(reference: str) -> str | None:
    """The reference when it is bibcodes, `;` between two, else None."""
    parts = reference.split(";")
    return reference if all(_BIBCODE.match(part) for part in parts) else None


def _references(
    lines: list[str],
    start: int,
    end: int,
    given: np.ndarray,
    table_end: int | None = None,
):
    """The cited reference of each row where `given`, else None.

    With `table_end`, the last column of the reference table that follows the
    reference, a row with neither is HASH's own value.
    """

    def reference(line: str) -> str | None:
        if table_end is not None and not field_of(line, start, table_end):
            return PARKER_2016
        return cited(field_of(line, start, end))

    return [
        reference(line) if has else None
        for line, has in zip(lines, given.tolist(), strict=True)
    ]


@dataclass
class Hash(NebulaCatalogue):
    """The planetary, protoplanetary and symbiotic nebulae of HASH."""

    source: Source = SOURCE
    path: Path = PATH
    # Whether `links` gives its nebulae their central stars (`planetary.py`).
    central_stars: bool = False

    def stage(self) -> Staged:
        lines = [
            line.ljust(2180)
            for line in rows.read_lines(self.path)
            if field_of(line, 216, 219) in STATUS
        ]
        domains = [field_of(line, 221, 226) for line in lines]
        kept = [domain in HOSTS for domain in domains]
        if not all(kept):
            logger.info(
                "HASH: %d rows of other galaxies wait for their hosts: %s",
                kept.count(False),
                [field_of(line, 1, 5) for line, k in zip(lines, kept) if not k],
            )
        lines = [line for line, k in zip(lines, kept) if k]
        hosts = [HOSTS[field_of(line, 221, 226)] for line in lines]
        given = [STATUS[field_of(line, 216, 219)] for line in lines]
        major = rows.numbers(lines, 381, 387, "99999.9")
        axes_reference = _references(lines, 407, 425, np.isfinite(major), 447)
        axes = np.array([r is not None for r in axes_reference])
        angle = rows.numbers(lines, 454, 456, "999")
        angle_reference = _references(lines, 467, 485, np.isfinite(angle) & axes)
        angled = np.array([r is not None for r in angle_reference])
        morphology = [field_of(line, 228, 228) or None for line in lines]
        morphology_reference = _references(
            lines, 236, 254, np.array([m is not None for m in morphology]), 277
        )
        classed = np.array([r is not None for r in morphology_reference])
        flux = rows.numbers(lines, 962, 969, "999.9999")
        flags = [field_of(line, 971, 975) for line in lines]
        flux_reference = _references(
            lines, 994, 1032, np.isfinite(flux) & (np.array(flags) != BLENDED)
        )
        fluxed = np.array([r is not None for r in flux_reference])
        logger.info(
            "HASH: values with a cited work, of those given: axes %d of %d,"
            " position angles %d of %d, morphologies %d of %d, H-alpha fluxes %d"
            " of %d (%d blended with [N II])",
            axes.sum(),
            np.isfinite(major).sum(),
            angled.sum(),
            np.isfinite(angle).sum(),
            classed.sum(),
            len(morphology) - morphology.count(None),
            fluxed.sum(),
            np.isfinite(flux).sum(),
            (np.isfinite(flux) & (np.array(flags) == BLENDED)).sum(),
        )
        major = np.where(axes, major, np.nan)
        names = [
            [
                name
                for name in (
                    field_of(line, 100, 130),
                    f"PN G{field_of(line, 7, 17)}",
                    field_of(line, 181, 214),
                )
                if name
            ]
            for line in lines
        ]
        return rows.staged(
            self.source,
            [field_of(line, 1, 5) for line in lines],
            rows.numbers(lines, 19, 27),
            rows.numbers(lines, 29, 37),
            major / 2 / rows.ARCSEC_PER_DEG,
            POSITION_ERROR,
            [g[0] for g in given],
            {
                "major_axis": major,
                "minor_axis": np.where(
                    axes, rows.numbers(lines, 394, 400, "99999.9"), np.nan
                ),
                "axes_reference": axes_reference,
                "position_angle": np.where(angled, angle, np.nan),
                "position_angle_reference": angle_reference,
                "status": [g[1] for g in given],
                "catalogue_status": [g[2] for g in given],
                "morphology": [m if c else None for m, c in zip(morphology, classed)],
                "morphology_detail": [
                    field_of(line, 230, 234) or None if c else None
                    for line, c in zip(lines, classed, strict=True)
                ],
                "morphology_reference": morphology_reference,
                "log_halpha_flux": np.where(fluxed, flux, np.nan),
                "log_halpha_flux_error": np.where(
                    fluxed, rows.numbers(lines, 977, 985, "99.999999"), np.nan
                ),
                "halpha_reference": flux_reference,
                "halpha_confused": [
                    flag == CONFUSED if f else None
                    for flag, f in zip(flags, fluxed, strict=True)
                ],
            },
            names,
            hosts,
        )
