"""The axis on the sky of the accretion disks of X-ray binaries, read from
papers.

An entry is one X-ray binary, keyed by the catalogue and Main_ID of its row
(`extrasolar.sources.xray_binaries`), as in `compact_masses`. `angle` is the
position angle, in deg east of north (ICRS), of the end of the axis that is
on the Sun's side of the plane of the sky. No catalogue lists these angles.

`kind` says what the paper measures:
- ORBIT: the axis of the orbit, which the outer disk follows.
- JET: the approaching jet. A jet follows the spin of the hole, and the outer
  disk can be tilted from it: a client calls such an angle assumed.

A jet is here when its paper measures the angle of resolved ejecta or of a
resolved jet, and a paper of `references` says which side approaches. A jet
whose angle changes (V404 Cyg, GRS 1915+105), a fit of a precession model, and
an angle that only a later paper quotes are not.
"""

from enum import StrEnum
from typing import NamedTuple

from space_map_data.constants.stars.compact_masses import (
    BLACKCAT_CATALOGUE,
    LMXB_CATALOGUE,
)
from space_map_data.constants.stars.literature import Reference, StarKey


class Kind(StrEnum):
    ORBIT = "orbit"
    JET = "jet"


class Axis(NamedTuple):
    # The paper of the angle first.
    references: tuple[str, ...]
    kind: Kind
    # Deg east of north, and its 1σ error.
    angle: float
    error: float


REFERENCES: dict[str, Reference] = {
    "carotenuto_2021": Reference(
        "Carotenuto et al. 2021",
        "The black hole transient MAXI J1348-630: evolution of the compact and"
        " transient jets during its 2019/2020 outburst",
        "https://arxiv.org/abs/2103.12190",
    ),
    "corbel_2002": Reference(
        "Corbel et al. 2002",
        "Large-scale, decelerating, relativistic X-ray jets from the"
        " microquasar XTE J1550-564",
        "https://arxiv.org/abs/astro-ph/0210224",
    ),
    "corbel_2005": Reference(
        "Corbel et al. 2005",
        "Discovery of X-ray jets in the microquasar H 1743-322",
        "https://arxiv.org/abs/astro-ph/0505526",
    ),
    "poutanen_2022": Reference(
        "Poutanen et al. 2022",
        "Black hole spin-orbit misalignment in the X-ray binary MAXI J1820+070",
        "https://arxiv.org/abs/2109.07511",
    ),
    "russell_2019": Reference(
        "Russell et al. 2019",
        "Disk-jet coupling in the 2017/2018 outburst of the Galactic black hole"
        " candidate X-ray binary MAXI J1535-571",
        "https://arxiv.org/abs/1906.00998",
    ),
    "steiner_2012": Reference(
        "Steiner, McClintock & Reid 2012",
        "The distance, inclination, and spin of the black hole microquasar H1743-322",
        "https://arxiv.org/abs/1111.2388",
    ),
    "wood_2024": Reference(
        "Wood et al. 2024",
        "Swift J1727.8-1613 has the largest resolved continuous jet ever seen"
        " in an X-ray binary",
        "https://arxiv.org/abs/2405.12370",
    ),
}

AXES: dict[StarKey, Axis] = {
    # The mean angle of the optical polarisation in quiescence, −19.7°, plus
    # 180°: the paper's case of the least tilt from the jet, with the
    # polarisation along the axis.
    (*LMXB_CATALOGUE, "MAXI J1820+070"): Axis(
        ("poutanen_2022",), Kind.ORBIT, 160.3, 1.2
    ),
    # The ejecta RK1.
    (*LMXB_CATALOGUE, "MAXI J1348-630"): Axis(
        ("carotenuto_2021",), Kind.JET, 33.2, 1.4
    ),
    # The knot S2.
    (*LMXB_CATALOGUE, "MAXI J1535-571"): Axis(("russell_2019",), Kind.JET, 124.7, 0.5),
    # XTE J1550-564: the eastern X-ray jet.
    (*LMXB_CATALOGUE, "V* V381 Nor"): Axis(("corbel_2002",), Kind.JET, 93.8, 0.9),
    # H 1743-322: the eastern X-ray jet, which the second paper finds to
    # approach.
    (*LMXB_CATALOGUE, "NAME XTE J17464-3213"): Axis(
        ("corbel_2005", "steiner_2012"), Kind.JET, 89.0, 1.5
    ),
    # The jet lies at −0.60°, and its southern side approaches.
    (*BLACKCAT_CATALOGUE, "Swift J1727.8-1613"): Axis(
        ("wood_2024",), Kind.JET, 179.4, 0.07
    ),
}
