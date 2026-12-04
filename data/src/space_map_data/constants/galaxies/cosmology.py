"""The cosmology that places the galaxies.

H0 is the value that the Cosmicflows-4 distances imply. Measured distances and
redshift distances then use one scale. The expansion history is flat ΛCDM with
the matter density of Planck 2018. Radiation is left out. It changes a
comoving distance by less than 0.1% below z = 2.
"""

import math

from space_map_data.constants.stars.literature import Reference

# km/s/Mpc (Tully et al. 2023, ±0.8 statistical, about ±3 systematic).
H0 = 74.6
# Planck 2018 VI, TT,TE,EE+lowE+lensing.
OMEGA_M = 0.315
OMEGA_LAMBDA = 1.0 - OMEGA_M
# km/s.
C = 299_792.458
# The IAU parsec: 648,000/π au.
KM_PER_MPC = 1e6 * 648_000 / math.pi * 149_597_870.7
# The Sun's velocity against the CMB (Planck 2018 I): km/s toward Galactic
# (l, b) in deg.
CMB_DIPOLE_SPEED = 369.82
CMB_DIPOLE_L = 264.021
CMB_DIPOLE_B = 48.253

# The 2M++ grid: 257 cells along each Galactic Cartesian axis, centres from
# -200 to 200 Mpc/h, smoothed with a Gaussian of 4 Mpc/h. Its lengths are
# velocities over 100 km/s/Mpc, so h converts them to Mpc at our H0.
TWOMPP_CELLS = 257
TWOMPP_HALF_SIZE = 200.0
TWOMPP_SMOOTHING = 4.0
TWOMPP_H = H0 / 100.0

REFERENCES = {
    "tully-2023": Reference(
        "Tully et al. 2023",
        "Cosmicflows-4",
        "https://doi.org/10.3847/1538-4357/ac94d8",
    ),
    "planck-2018-vi": Reference(
        "Planck Collaboration 2020",
        "Planck 2018 results. VI. Cosmological parameters",
        "https://doi.org/10.1051/0004-6361/201833910",
    ),
    "planck-2018-i": Reference(
        "Planck Collaboration 2020",
        "Planck 2018 results. I. Overview and the cosmological legacy of Planck",
        "https://doi.org/10.1051/0004-6361/201833880",
    ),
    "carrick-2015": Reference(
        "Carrick et al. 2015",
        "Cosmological parameters from the comparison of peculiar velocities"
        " with predictions from the 2M++ density field",
        "https://doi.org/10.1093/mnras/stv547",
    ),
}
