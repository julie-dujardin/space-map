"""The radii of neutron stars from NICER, read from papers.

NICER models the X-ray pulses of hot spots on a millisecond pulsar, and the
fit gives the equatorial radius and the mass. The result rests on the model
of the spots, the atmosphere and the priors, so two teams or two models can
disagree. An entry is the J name of the pulsar and the paper's preferred
result: the radius in km and the mass in M☉, each the median with the
16-84% interval. The mass counts only where pulsar timing gives none
(`pulsars.neutron_stars`): for J0437 and J0740 it is the radio prior.

The pick for each pulsar:
- J0030+0451: Vinciguerra et al. 2024 find the strongest evidence for the
  PDT-U model, with the joint NICER and XMM-Newton data.
- J0437-4715: Choudhury et al. 2024. Miller et al. 2026 add a non-thermal
  component and find 11.8 to 15.1 km, but that paper is a draft whose values
  are not final.
- J0740+6620: Salmi et al. 2024, the same team and pipeline as the other
  four. Dittmann et al. 2024 find 12.92 +2.09 -1.13 km from the same data,
  12.76 +1.49 -1.02 km with the same 16 km limit.
- J1231-1411: Salmi et al. 2024 give converged results only with a limited
  prior on the radius. Their run with a flat prior from 10 to 14 km is from
  this pulsar's data alone; their headline run takes its prior from other
  stars.
- J0614-3329: Mauviard et al. 2025.
"""

from typing import NamedTuple

from space_map_data.constants.stars.binaries import Value
from space_map_data.constants.stars.literature import Reference


class Measurement(NamedTuple):
    reference: str
    # km.
    radius: Value
    # M☉.
    mass: Value


MEASUREMENTS: dict[str, Measurement] = {
    # Table 7 and Section 6.1, PDT-U, NICER and XMM-Newton.
    "J0030+0451": Measurement(
        "vinciguerra_2024", Value(14.44, 0.88, 1.05), Value(1.70, 0.18, 0.19)
    ),
    # Abstract.
    "J0437-4715": Measurement(
        "choudhury_2024", Value(11.36, 0.95, 0.63), Value(1.418, 0.037)
    ),
    # Abstract.
    "J0614-3329": Measurement(
        "mauviard_2025", Value(10.29, 1.01, 0.86), Value(1.44, 0.06, 0.07)
    ),
    # Abstract.
    "J0740+6620": Measurement(
        "salmi_2024a", Value(12.49, 1.28, 0.88), Value(2.073, 0.069)
    ),
    # Section 3 and its table of the run with R_eq ~ U(10, 14) km.
    "J1231-1411": Measurement(
        "salmi_2024b", Value(13.52, 0.32, 0.50), Value(1.06, 0.06, 0.04)
    ),
}

REFERENCES: dict[str, Reference] = {
    "choudhury_2024": Reference(
        "Choudhury et al. 2024",
        "A NICER view of the nearest and brightest millisecond pulsar: PSR J0437-4715",
        "https://arxiv.org/abs/2407.06789",
    ),
    "mauviard_2025": Reference(
        "Mauviard et al. 2025",
        "A NICER view of the 1.4 M☉ edge-on pulsar PSR J0614-3329",
        "https://arxiv.org/abs/2506.14883",
    ),
    "salmi_2024a": Reference(
        "Salmi et al. 2024",
        "The radius of the high-mass pulsar PSR J0740+6620 with 3.6 yr of NICER data",
        "https://arxiv.org/abs/2406.14466",
    ),
    "salmi_2024b": Reference(
        "Salmi et al. 2024",
        "A NICER view of PSR J1231-1411: a complex case",
        "https://arxiv.org/abs/2409.14923",
    ),
    "vinciguerra_2024": Reference(
        "Vinciguerra et al. 2024",
        "An updated mass-radius analysis of the 2017-2018 NICER data set of"
        " PSR J0030+0451",
        "https://arxiv.org/abs/2308.09469",
    ),
}
