"""The central black holes of galaxies: the methods of their masses, best
first, and the masses that papers give beyond the catalogues.

A mass counts when it comes from the motions of matter about the hole or from
reverberation mapping. A mass from a scaling relation or from a single
spectrum does not count. A hole with a mass that counts is confirmed.

METHODS ranks the methods by how directly they weigh the hole, best first:

- `orbits`: the orbits of single stars about the hole.
- `maser`: the Keplerian rotation of a disk of water masers.
- `shadow`: the angular size of the ring of lensed light about the hole.
- `stellar dynamics`: a model of the motions of the stars of the nucleus.
- `gas dynamics`: a model of the rotation of the gas of the nucleus.
- `reverberation`: the delay of the broad lines after the continuum, with
  the virial factor of the AGN Black Hole Mass Database.

A hole takes the mass of the best method, then of the first source in
`tables.BLACK_HOLE_MASS_SOURCES`. A stated error does not rank a mass.

A mass of a method of SCALED comes from an angle and a velocity, so it is
proportional to the distance that its work adopts. An orbit mass is not. An
astrometric orbit alone gives a mass proportional to the cube of the
distance. A fit of the orbits with the radial velocities fits the distance
with the mass, as GRAVITY's fit of R0. A mass whose work fits the distance
(`BlackHole.fits_distance`) holds at that distance only.

LITERATURE holds the masses of papers, keyed by a name of ours that never
changes. Its host is a key of the galaxy list or a name that SIMBAD knows.
"""

import math
from typing import NamedTuple

from space_map_data.constants.galaxies import literature
from space_map_data.constants.stars.literature import Reference
from space_map_data.galaxy.geometry import R0

ORBITS = "orbits"
MASER = "maser"
SHADOW = "shadow"
STELLAR_DYNAMICS = "stellar dynamics"
GAS_DYNAMICS = "gas dynamics"
REVERBERATION = "reverberation"
METHODS = (ORBITS, MASER, SHADOW, STELLAR_DYNAMICS, GAS_DYNAMICS, REVERBERATION)
SCALED = frozenset({MASER, SHADOW, STELLAR_DYNAMICS, GAS_DYNAMICS})


class BlackHole(NamedTuple):
    # None for a hole that has no name of its own.
    name: str | None
    # The Wikidata item, checked against Wikidata.
    qid: str | None
    # A key of the galaxy list, or None for a galaxy of the catalogues.
    host: str | None
    # The names of a galaxy of the catalogues, as SIMBAD knows them.
    host_names: tuple[str, ...]
    # Solar masses, with the 1σ error.
    mass: float
    mass_error: float
    method: str
    # pc, the distance that the work adopts or fits.
    distance: float
    # A key of REFERENCES.
    reference: str
    # True: the work fits `distance` with the mass.
    fits_distance: bool


REFERENCES: dict[str, Reference] = {
    "eht_2019": Reference(
        "Event Horizon Telescope Collaboration 2019",
        "First M87 Event Horizon Telescope results. VI. The shadow and mass of"
        " the central black hole (ApJL 875, L6)",
        "https://doi.org/10.3847/2041-8213/ab1141",
    ),
    "gravity_2022": literature.REFERENCES["gravity_2022"],
    "humphreys_2013": Reference(
        "Humphreys et al. 2013",
        "Toward a new geometric distance to the active galaxy NGC 4258. III."
        " Final results and the Hubble constant (ApJ 775, 13)",
        "https://doi.org/10.1088/0004-637X/775/1/13",
    ),
}

LITERATURE: dict[str, BlackHole] = {
    # Sgr A*, at the R0 = 8277 pc that the orbits fit, with the statistical
    # error (Sect. 4, Table B.1).
    "sgr-a-star": BlackHole(
        "Sgr A*",
        "Q237284",
        literature.MILKY_WAY,
        (),
        4.297e6,
        0.012e6,
        ORBITS,
        R0,
        "gravity_2022",
        True,
    ),
    # The statistical and systematic errors in quadrature, at 16.8 Mpc
    # (abstract).
    "m87-star": BlackHole(
        "M87*",
        "Q3841190",
        None,
        ("M 87",),
        6.5e9,
        round(math.hypot(0.2, 0.7), 2) * 1e9,
        SHADOW,
        16.8e6,
        "eht_2019",
        False,
    ),
    # The base model, which fits the distance too (Table 3).
    "ngc-4258": BlackHole(
        None,
        None,
        None,
        ("NGC 4258",),
        4.00e7,
        0.09e7,
        MASER,
        7.60e6,
        "humphreys_2013",
        True,
    ),
}


def black_hole_qids() -> set[str]:
    """The Wikidata items of the holes of the paper table."""
    return {hole.qid for hole in LITERATURE.values() if hole.qid}
