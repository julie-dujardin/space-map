"""Where a pulsar is placed.

A measured distance beats the free-electron model. Among measured ones the
smallest stated error wins; one without an error comes after those with one,
in the order given. A parallax counts from MIN_PARALLAX_OVER_ERROR, the cut of
a positionable Gaia star. A member of a globular cluster takes its cluster's
distance. With nothing measured:
- ATNF's distance bounds (DIST_AMN, DIST_AMX) place the pulsar at their
  middle when (max − min)/middle ≤ MAX_BOUNDS_WIDTH; else they place nothing
  and stay as bounds. A lower bound alone never places;
- else YMW16's DM distance places it, except at the model's edge, YMW16_EDGE,
  which stands for "beyond" and places nothing.
The methods of `bounds` and `ymw16` are of low accuracy.
"""

from dataclasses import dataclass

from space_map_data.download.providers.stars.gaia_bulk import MIN_PARALLAX_OVER_ERROR

PC_PER_KPC = 1000.0
# kpc: YMW16 gives this distance to a DM that its Galaxy cannot hold.
YMW16_EDGE = 25.0
MAX_BOUNDS_WIDTH = 0.3

# `distance_method`: ATNF's or McGill's distance from independent
# information, a parallax, the cluster of the pulsar, the middle of bounds,
# the YMW16 DM distance.
INDEPENDENT, PARALLAX, CLUSTER, BOUNDS, YMW16 = (
    "independent",
    "parallax",
    "cluster",
    "bounds",
    "ymw16",
)


@dataclass(frozen=True)
class Measured:
    """A distance in kpc with its 1σ errors (None when not stated), what it
    rests on, the catalogue key that gives it and that catalogue's reference."""

    distance: float
    minus: float | None
    plus: float | None
    method: str
    catalogue: str
    reference: str | None = None

    @property
    def error(self) -> float:
        if self.minus is None or self.plus is None:
            return float("inf")
        return max(self.minus, self.plus)


def from_parallax(
    parallax: float,
    error: float,
    catalogue: str,
    reference: str | None = None,
) -> Measured | None:
    """The distance of a parallax in mas, None under the cut."""
    if not error or parallax / error < MIN_PARALLAX_OVER_ERROR:
        return None
    distance = 1 / parallax
    return Measured(
        distance,
        distance - 1 / (parallax + error),
        1 / (parallax - error) - distance,
        PARALLAX,
        catalogue,
        reference,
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
    cluster: Measured | None = None,
    bounds: tuple[float | None, float | None] = (None, None),
    ymw16: float | None = None,
) -> Placed:
    """The placement of a pulsar from its distances in kpc. `catalogue` gives
    its bounds and its YMW16 distance."""
    if cluster is not None:
        return _placed(cluster)
    if measured:
        return _placed(min(measured, key=lambda found: found.error))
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
