"""Where the catalogues that claim PGC numbers put each galaxy.

HECATE and Cosmicflows-4 claim the PGC number of each row. The engine finds a
claimed ID only near the row, so two catalogues that put one PGC number far
apart give it to two IDs. A row is misplaced when another of these
catalogues and SIMBAD's object of the number both put the number farther
from the row than LINK_RADIUS and the row's extent, within LINK_RADIUS of
each other. A misplaced row mints nothing and claims nothing; the other
catalogue's row gives the galaxy. Where SIMBAD agrees with neither row, both
stay. A NED-LVS row has no PGC number, so it takes those of its SIMBAD
object, and it is misplaced when each of them is. It drops each SIMBAD link
to a PGC number that one of these catalogues puts far from it: the engine
finds an id only near the row, so such a link would give the number to a
second ID.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.idents import LINK_RADIUS, PGC, Idents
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

    def _positions(self) -> list[Positions]:
        if not self._read:
            self._read = [read() for read in self.readers]
        return self._read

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
        reach = np.fmax(LINK_RADIUS, size)
        simbad_ra, simbad_dec = idents.place_of(pgc)
        wrong = np.zeros(len(pgc), bool)
        for other in self._positions():
            if other.name == name:
                continue
            other_ra, other_dec = _place(other, pgc)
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

    def near_links(
        self,
        name: str,
        ra: np.ndarray,
        dec: np.ndarray,
        size: np.ndarray,
        links: pa.ListArray,
    ) -> pa.ListArray:
        """`links` of the rows of the catalogue `name` without the PGC
        numbers that a catalogue puts farther from the row than LINK_RADIUS
        and its extent. SIMBAD gives some objects the number of another
        galaxy too (MCG+09-19-108 holds PGC 35595 and 39595)."""
        flat = pc.list_flatten(links)
        parent = pc.list_parent_indices(links).to_numpy()
        is_pgc = pc.and_(
            pc.equal(flat.field("catalogue"), PGC[0]),
            pc.equal(flat.field("release"), PGC[1]),
        ).to_numpy(zero_copy_only=False)
        texts = flat.field("catalogue_id").to_pylist()
        number = np.array([int(t) if p else 0 for t, p in zip(texts, is_pgc)], np.int64)
        reach = np.fmax(LINK_RADIUS, size)[parent]
        far = np.zeros(number.size, bool)
        for other in self._positions():
            other_ra, other_dec = _place(other, number)
            far |= sky.separation(ra[parent], dec[parent], other_ra, other_dec) > reach
        if far.any():
            logger.warning(
                "%s: %d SIMBAD links name a PGC number that another catalogue"
                " puts far from the row, so they are dropped: PGC %s",
                name,
                int(far.sum()),
                ", ".join(map(str, number[far][:20].tolist())),
            )
        counts = np.bincount(parent[~far], minlength=len(links))
        offsets = np.concatenate([[0], np.cumsum(counts)]).astype(np.int32)
        return pa.ListArray.from_arrays(
            offsets, flat.filter(pa.array(~far)), mask=links.is_null()
        )


def _place(positions: Positions, pgc: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The position of each PGC number in `positions`, NaN where it has none."""
    order = np.argsort(positions.pgc)
    keys = positions.pgc[order]
    return (
        map_sorted(keys, positions.ra[order], pgc, np.nan),
        map_sorted(keys, positions.dec[order], pgc, np.nan),
    )
