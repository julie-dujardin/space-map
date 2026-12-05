"""The rule that makes the dark companion of a binary orbit a black hole.

A companion is a black hole when its mass is surely over the heaviest
neutron star and over twice that of its luminous star, and it gives no
light. Its 16th percentile of mass must be over MIN_MASS and over MASS_RATIO
times the 84th percentile of its star's mass. A paper's 1σ bounds take the
place of these percentiles.

Gaia DR4 tells that a companion gives no light in two ways:
- an astrometric orbit with no velocities (ORBITAL_M1) tests a range of flux
  ratios, and a range from 0 to 0 says that only a dark companion fits;
- a combined astrometric and velocity solution, or an astrometric orbit with
  the RVS velocities (LIA), measures the flux ratio. Its upper bound must be
  under MAX_FLUX_RATIO.
A spectroscopic or eclipsing solution alone, or a resolved pair, gives no
such test.
"""

from typing import overload

import numpy as np

# Solar masses: over the maximum mass of a neutron star.
MIN_MASS = 3.0
MASS_RATIO = 2.0
# Of the companion's G flux to its star's.
MAX_FLUX_RATIO = 0.1

# The Gaia DR4 combination method whose flux ratio range tells darkness.
ASTROMETRIC_ONLY = "ORBITAL_M1"
# The Gaia DR4 combination methods that measure the flux ratio.
MEASURED_FLUX = frozenset({"ASTROSPECTROSB1_M1", "ORBITAL_SB1_M1", "ORBITAL_LIA_M1"})

# The Metadata class of such a companion, and the basis of that class: a
# Gaia orbit alone, or a paper's masses.
BLACK_HOLE = "black hole"
CANDIDATE = "candidate"
CONFIRMED = "confirmed"


@overload
def is_black_hole(star_upper: float, companion_lower: float) -> bool: ...
@overload
def is_black_hole(
    star_upper: np.ndarray, companion_lower: np.ndarray
) -> np.ndarray: ...
def is_black_hole(
    star_upper: float | np.ndarray, companion_lower: float | np.ndarray
) -> bool | np.ndarray:
    """Whether the mass bounds of a dark companion and its star pass the rule,
    for numbers or arrays. A NaN bound fails."""
    with np.errstate(invalid="ignore"):
        return (companion_lower > MIN_MASS) & (
            companion_lower > MASS_RATIO * star_upper
        )
