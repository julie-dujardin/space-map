"""Where the catalogues that claim PGC numbers put each galaxy.

HECATE and Cosmicflows-4 claim the PGC number of each row. The engine finds a
claimed ID only near the row, so two catalogues that put one PGC number far
apart give it to two IDs. A row is misplaced when another of these
catalogues and SIMBAD's object of the number both put the number farther
from the row than LINK_RADIUS and the row's extent, within LINK_RADIUS of
each other. A misplaced row mints nothing and claims nothing; the other
catalogue's row gives the galaxy. Where SIMBAD agrees with neither row, both
stay.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.idents import LINK_RADIUS, Idents
from space_map_data.utils.arrays import map_sorted

logger = logging.getLogger(__name__)


class Positions(NamedTuple):
    """The ICRS position in deg of each galaxy of one catalogue, by PGC
    number."""

    name: str
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray


@dataclass
class Places:
    """The positions of the galaxies of several catalogues. Each is read once,
    at the first call."""

    readers: Sequence[Callable[[], Positions]] = ()
    _read: list[Positions] = field(default_factory=list)

    def misplaced(
        self,
        name: str,
        pgc: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        idents: Idents,
    ) -> np.ndarray:
        """Whether each row of the catalogue `name` is misplaced. `size` is
        the radius of the row's extent in arcsec, NaN where unknown."""
        if not self._read:
            self._read = [read() for read in self.readers]
        reach = np.fmax(LINK_RADIUS, size)
        simbad_ra, simbad_dec = idents.place_of(pgc)
        wrong = np.zeros(len(pgc), bool)
        for other in self._read:
            if other.name == name:
                continue
            order = np.argsort(other.pgc)
            keys = other.pgc[order]
            other_ra = map_sorted(keys, other.ra[order], pgc, np.nan)
            other_dec = map_sorted(keys, other.dec[order], pgc, np.nan)
            wrong |= (sky.separation(ra, dec, other_ra, other_dec) > reach) & (
                sky.separation(other_ra, other_dec, simbad_ra, simbad_dec)
                <= LINK_RADIUS
            )
        wrong &= sky.separation(ra, dec, simbad_ra, simbad_dec) > reach
        if wrong.any():
            logger.warning(
                "%s: %d rows sit far from where another catalogue and SIMBAD put"
                " their PGC number, so they mint nothing: PGC %s",
                name,
                int(wrong.sum()),
                ", ".join(map(str, pgc[wrong][:20].tolist())),
            )
        return wrong
