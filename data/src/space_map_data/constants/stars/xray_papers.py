"""The X-ray binaries beyond the Milky Way and the Magellanic Clouds that a
paper resolves, read from papers.

An entry is a binary whose compact object has a dynamical mass, disputed or
not, or whose pulsations make it a neutron star. Its catalogue is
PAPERS_CATALOGUE (`constants.stars.compact_masses`): its masses,
inclination, donor and any distance of its own are in the tables of that
module, its ephemeris in `constants.stars.xray_ephemerides`. A binary is in
the galaxy of the PGC number `host`, and takes that galaxy's distance at the
commit. The position is J2000, from the paper of the comment.
`compact` is "BH" or "NS", as Fortin writes it. `period` is the orbital
period in days with its 1σ error, from `period_reference`, for a binary
that has no ephemeris. `spin_period` is the pulse period in s with its 1σ
error, from `spin_period_reference`.

The research is in space-map-cache/compact-objects/HANDOFF-xgal-xrb.md.
"""

from typing import NamedTuple

from space_map_data.constants.stars.binaries import Value


class PaperBinary(NamedTuple):
    name: str
    ra: float
    dec: float
    host: int
    compact: str
    donor_spectral_type: str
    period: Value | None = None
    period_reference: str | None = None
    eccentricity: float | None = None
    spin_period: Value | None = None
    spin_period_reference: str | None = None


BINARIES: tuple[PaperBinary, ...] = (
    # Pietsch et al. 2006; donor O9 II (Ramachandran et al. 2022), e from
    # Orosz et al. 2007. In M33.
    PaperBinary(
        "M33 X-7", 23.39217, 30.53656, 5818, "BH", "O9 II", eccentricity=0.0185
    ),
    # Bauer & Brandt 2004; donor WNE (Clark & Crowther 2004, as Silverman &
    # Filippenko 2008 quote it). In IC 10.
    PaperBinary("IC 10 X-1", 5.12121, 59.28110, 1305, "BH", "WNE"),
    # Carpano et al. 2007; donor WN5 (Crowther et al. 2010). In NGC 300.
    PaperBinary("NGC 300 X-1", 13.79167, -37.70335, 3238, "BH", "WN5"),
    # CXO J140332.3+542103; donor WN8 (Liu et al. 2013). In M101.
    PaperBinary(
        "M101 ULX-1",
        210.88458,
        54.35083,
        50063,
        "BH",
        "WN8",
        Value(8.24, 0.1),
        "liu_2013",
    ),
    # Motch et al. 2014, donor B9Ia; the spin at MJD 57001 of the discovery
    # paper. In NGC 7793.
    PaperBinary(
        "NGC 7793 P13",
        359.46208,
        -32.62406,
        73049,
        "NS",
        "B9Ia",
        Value(63.9, 0.6),
        "furst_2018",
        spin_period=Value(0.4183891, 1e-7),
        spin_period_reference="israel_2017",
    ),
)
