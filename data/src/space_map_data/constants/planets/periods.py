"""The sidereal orbital periods of the planets and Pluto.

JPL, "Planetary Physical Parameters"
(https://ssd.jpl.nasa.gov/planets/phys_par.html). The period of osculating
elements is no substitute: the pull of the other giants swings it by up to 1 %
for Uranus.
"""

# NAIF id → Julian years of 365.25 days.
SIDEREAL_PERIOD_YEARS: dict[int, float] = {
    199: 0.2408467,
    299: 0.6151973,
    399: 1.0000174,
    499: 1.8808476,
    599: 11.862615,
    699: 29.447498,
    799: 84.016846,
    899: 164.79132,
    999: 247.92065,
}
