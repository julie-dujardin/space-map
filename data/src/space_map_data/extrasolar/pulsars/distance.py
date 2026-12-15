"""Where a pulsar is placed.

The best kind of measured distance places a pulsar (`Measured.rank`), best
first:
0. CLUSTER_MEMBER: the distance of its globular cluster;
1. VLBI_TIMING: a parallax of Chatterjee's list from VLBI and timing together;
2. VLBI: a VLBI parallax;
3. TIMING: a timing parallax, or ATNF's PX, whose method ATNF does not name;
4. OPTICAL: an HST or Gaia parallax of Chatterjee's list;
5. OWN: a paper's distance of the pulsar, as ATNF's DIST_A, McGill's, or a
   distance of the list that is no parallax (from the orbital decay);
6. HOST: the distance of its Magellanic Cloud (`in_cloud`).
In a rank the smallest relative error wins, and a distance with no error
comes last. A parallax counts from MIN_PARALLAX_OVER_ERROR, the cut of a
positionable Gaia star. The point's own Gaia parallax competes in
`placement`. A Cloud member always has the Cloud's distance, so YMW16 and
bounds never place it. With nothing measured:
- ATNF's distance bounds (DIST_AMN, DIST_AMX) place the pulsar at their
  middle when (max − min)/middle ≤ MAX_BOUNDS_WIDTH; else they place nothing
  and stay as bounds. A lower bound alone never places;
- else YMW16's DM distance (Galactic mode) places it, except at the model's
  edge, YMW16_EDGE, which stands for "beyond" and places nothing.
The methods `bounds`, `ymw16` and `galaxy` are of low accuracy.
"""

from dataclasses import dataclass

from space_map_data.download.providers.stars.gaia_bulk import MIN_PARALLAX_OVER_ERROR
from space_map_data.extrasolar.sources.distances import (
    GALAXY,
    MAGELLANIC_CLOUDS,
    Cloud,
)

PC_PER_KPC = 1000.0
# kpc: YMW16 gives this distance to a DM that its Galaxy cannot hold.
YMW16_EDGE = 25.0
MAX_BOUNDS_WIDTH = 0.3

# `distance_method`: a paper's distance of the pulsar, a parallax, the
# cluster of the pulsar, the middle of bounds, the YMW16 DM distance. A
# Cloud's distance has `sources.distances.GALAXY`.
INDEPENDENT, PARALLAX, CLUSTER, BOUNDS, YMW16 = (
    "independent",
    "parallax",
    "cluster",
    "bounds",
    "ymw16",
)
# `Measured.rank`, best first.
CLUSTER_MEMBER, VLBI_TIMING, VLBI, TIMING, OPTICAL, OWN, HOST = range(7)
# The rank of each method of Chatterjee's list, by its first word.
LIST_RANKS = {"VLBI": VLBI, "Timing": TIMING, "Optical": OPTICAL, "Gaia": OPTICAL}


@dataclass(frozen=True)
class Measured:
    """A distance in kpc with its 1σ errors (None when not stated), what it
    rests on, its rank, the catalogue key that gives it and that catalogue's
    reference."""

    distance: float
    minus: float | None
    plus: float | None
    method: str
    rank: int
    catalogue: str
    reference: str | None = None

    @property
    def relative_error(self) -> float:
        if self.minus is None or self.plus is None:
            return float("inf")
        return max(self.minus, self.plus) / self.distance


def list_rank(method: str) -> int:
    """The rank of a value of Chatterjee's list by its `Method`."""
    rank = LIST_RANKS.get(method.split(" ", 1)[0], OWN)
    return VLBI_TIMING if rank == VLBI and "Timing" in method else rank


def from_parallax(
    parallax: float,
    error: float,
    rank: int,
    catalogue: str,
    reference: str | None = None,
) -> Measured | None:
    """The distance of a parallax in mas, None under the cut. A value of
    rank OWN is a distance that is no parallax."""
    if not error or parallax / error < MIN_PARALLAX_OVER_ERROR:
        return None
    distance = 1 / parallax
    return Measured(
        distance,
        distance - 1 / (parallax + error),
        1 / (parallax - error) - distance,
        INDEPENDENT if rank == OWN else PARALLAX,
        rank,
        catalogue,
        reference,
    )


def in_cloud(cloud: Cloud) -> Measured:
    """The distance of a Magellanic Cloud, which its members have."""
    error = cloud.error / PC_PER_KPC
    return Measured(
        cloud.distance / PC_PER_KPC,
        error,
        error,
        GALAXY,
        HOST,
        MAGELLANIC_CLOUDS.name,
        cloud.reference,
    )


@dataclass(frozen=True)
class Placed:
    """The distance columns of a Pulsar timing row, in pc."""

    distance: float | None = None
    lower: float | None = None
    upper: float | None = None
    method: str | None = None
    catalogue: str | None = None
    reference: str | None = None

    @property
    def columns(self) -> dict[str, object]:
        return {
            "distance": self.distance,
            "distance_lower": self.lower,
            "distance_upper": self.upper,
            "distance_method": self.method,
            "distance_catalogue": self.catalogue,
            "distance_reference": self.reference,
        }


def _pc(value: float | None) -> float | None:
    return None if value is None else value * PC_PER_KPC


def _placed(found: Measured) -> Placed:
    return Placed(
        _pc(found.distance),
        None if found.minus is None else _pc(found.distance - found.minus),
        None if found.plus is None else _pc(found.distance + found.plus),
        found.method,
        found.catalogue,
        found.reference,
    )


def place(
    measured: list[Measured],
    catalogue: str,
    bounds: tuple[float | None, float | None] = (None, None),
    ymw16: float | None = None,
) -> Placed:
    """The placement of a pulsar from its distances in kpc. `catalogue` gives
    its bounds and its YMW16 distance."""
    if measured:
        return _placed(
            min(measured, key=lambda found: (found.rank, found.relative_error))
        )
    low, high = bounds
    if low is not None or high is not None:
        if low is not None and high is not None:
            middle = (low + high) / 2
            if (high - low) / middle <= MAX_BOUNDS_WIDTH:
                return Placed(_pc(middle), _pc(low), _pc(high), BOUNDS, catalogue)
        return Placed(None, _pc(low), _pc(high), BOUNDS, catalogue)
    if ymw16 is not None and ymw16 < YMW16_EDGE:
        return Placed(_pc(ymw16), method=YMW16, catalogue=catalogue)
    return Placed()
