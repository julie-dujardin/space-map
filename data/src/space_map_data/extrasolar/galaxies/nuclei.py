"""Gaia rows at the centre of a galaxy.

Gaia measures the nucleus of many galaxies as a point source. Such a row is
not a star. The Gaia pass does not stage it, so it mints and claims nothing,
and a DR3 ID that only it claims is not kept. A Gaia row within RADIUS of a
galaxy centre is a nucleus. It is a Milky Way star in front of the galaxy
when it has a DR4 orbital solution, or when its parallax or its proper
motion is significant, Gaia's classifier does not call it a galaxy, and
Gaia does not list it in its galaxy candidates. An orbit outranks the galaxy
flags, so a galaxy candidate with an orbit is a star: an orbit is the motion
of a star around a companion, and the star systems look its star up by its
DR4 id. The astrometry of a nucleus is spurious. Most rows at a centre that
Gaia calls galaxies have a proper motion of more than 20σ, so the
classifier is necessary. The rule reads only the row's own values, so it
holds at each ingest.

The `named_dr4` rows carry no orbit columns. They are the rows that the
regions' gaia_source files lack, and the NSS tables hold only the solutions
of the stars of those files, so none of them has an orbit.

The thresholds separate the Gaia DR3 rows near 263,045 HECATE, LVDB, LVG and
Cosmicflows-4 centres from the chance stars 10-30″ from a centre.
"""

import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

import numpy as np
import pyarrow as pa
from scipy.spatial import KDTree

from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.sources.gaia_orbits import SOLUTION_TYPE
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)

# arcsec. Rows that Gaia calls galaxies sit up to 2-3″ from a catalogue
# centre; past 2″ chance stars grow faster than nuclei.
RADIUS = 2.0
# A row of the chance stars falls under both in 0.6% of cases.
MIN_PARALLAX_SIGNIFICANCE = 10.0
MIN_PM_SIGNIFICANCE = 10.0
# The DSC galaxy probability of the row's release over this calls a row a
# galaxy. 0.04% of the DR3 chance stars.
GALAXY_PROBABILITY = 0.5
COLUMNS = (
    "parallax",
    "parallax_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
    "classprob_dsc_combmod_galaxy",
)


def star(rows: pa.Table) -> np.ndarray:
    """True where a row is a Milky Way star by the rule above."""
    values = {name: floats(rows, name) for name in COLUMNS}
    with np.errstate(divide="ignore", invalid="ignore"):
        parallax = values["parallax"] / values["parallax_error"]
        motion = np.hypot(
            values["pmra"] / values["pmra_error"],
            values["pmdec"] / values["pmdec_error"],
        )
    significant = (parallax > MIN_PARALLAX_SIGNIFICANCE) | (
        motion > MIN_PM_SIGNIFICANCE
    )
    galaxy = (values["classprob_dsc_combmod_galaxy"] > GALAXY_PROBABILITY) | rows[
        "in_galaxy_candidates"
    ].fill_null(False).to_numpy(zero_copy_only=False)
    orbit = rows[SOLUTION_TYPE].is_valid().to_numpy(zero_copy_only=False)
    return orbit | (significant & ~galaxy)


@dataclass
class Nuclei:
    """The galaxy centres, and the counts of the rows that `drop` saw."""

    ra: np.ndarray
    dec: np.ndarray
    radius: float = RADIUS
    counts: dict[str, int] = field(
        default_factory=lambda: {"dropped": 0, "kept as stars": 0}
    )

    def __post_init__(self) -> None:
        # A catalogue row with no position has no centre.
        placed = np.isfinite(self.ra) & np.isfinite(self.dec)
        self._tree = (
            KDTree(unit_vectors(self.ra[placed], self.dec[placed]))
            if placed.any()
            else None
        )
        self._chord = 2 * np.sin(np.radians(self.radius / 3600) / 2)

    def near(self, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        """True where a point is within the radius of a centre."""
        near = np.zeros(ra.shape, bool)
        # The engine drops a row with no position later.
        placed = np.flatnonzero(np.isfinite(ra) & np.isfinite(dec))
        if self._tree is not None and placed.size:
            distance, _ = self._tree.query(
                unit_vectors(ra[placed], dec[placed]), distance_upper_bound=self._chord
            )
            near[placed] = np.isfinite(distance)
        return near

    def drop(self, batches: Iterable[pa.Table]) -> Iterator[pa.Table]:
        """The Gaia `batches` without the nuclei."""
        for batch in batches:
            near = self.near(floats(batch, "match_ra"), floats(batch, "match_dec"))
            if not near.any():
                yield batch
                continue
            kept = star(batch.filter(pa.array(near)))
            self.counts["kept as stars"] += int(kept.sum())
            self.counts["dropped"] += int((~kept).sum())
            keep = ~near
            keep[np.flatnonzero(near)[kept]] = True
            yield batch.filter(pa.array(keep))
        logger.info("galaxy nuclei: %s", self.counts)
