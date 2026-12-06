"""The group catalogues of Kourkchi & Tully 2017 and Tully 2015.

Kourkchi & Tully 2017 (KT17) group the galaxies within 3,500 km/s: table 2
gives each group's 1PGC, member count, Galactic centre, heliocentric
velocity, velocity dispersion, mass from the Ks luminosity and
second-turnaround radius, and table 3 the group and the position of each
galaxy. Tully 2015 (T15) groups the 2MASS galaxies with Ks < 11.75 out to
about 24,000 km/s: table 3 gives each group's 1PGC, member count,
supergalactic centre, velocity dispersion, luminosity mass and
second-turnaround radius, and table 5 the group, the Galactic position and
the heliocentric velocity of each galaxy. A T15 group's redshift is the
median CMB z of its table 5 galaxies as the galaxy catalogues give them
(`Membership.redshift_of`). For about 150 groups, table 5's HV and Vcmba
disagree by more than 1,500 km/s, and HECATE backs each column about as
often (NGC 6051: HV 37,670, Vcmba 9,902, HECATE 9,570 km/s), so neither
column gives it. A group none of whose galaxies has a redshift takes its
table 3 velocity, with Tully et al. 2013's cosmological adjustment taken off
(`unadjusted`).

The catalogues give no galaxy rows: a galaxy is a row of HECATE or
Cosmicflows-4, and these catalogues give its group (`groups.Membership`).
Neither gives a measured group distance: KT17's comes from Cosmicflows-3,
which Cosmicflows-4 replaces, and T15's from the velocity. Cosmicflows-4
gives the group distances.

KT17 also joins its groups in associations (table 4: centre, velocity in the
Local Sheet frame, distance, mass from the Ks luminosity, first-turnaround
radius; table 2: the association of each group), keyed by the 1PGC of the
association's most luminous group (`ASSOCIATION_KEY`). An association mints
when two or more of its groups mint. It is the parent of its groups that
have no supercluster. KT17 name an association after the dominant galaxy of
that group ("M 81 Association", `rows.group_name`). Its distance is table
4's, the weighted mean of its galaxies' Cosmicflows-3 distances: no later
catalogue gives an association a distance.

Licence: none stated for either. Cite Kourkchi & Tully 2017 (ApJ 843, 16)
and Tully 2015 (AJ 149, 171).
"""

import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import NamedTuple

import astropy.units as u
import numpy as np
import pyarrow as pa
from astropy.coordinates import SkyCoord

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.constants.galaxies.literature import LOCAL_GROUP
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.groups import (
    GROUP_KEY,
    LUMINOSITY_MASS,
    Group,
    GroupCatalogue,
    Listing,
    Membership,
    icrs,
)
from space_map_data.extrasolar.galaxies.tree import (
    CMB,
    HELIOCENTRIC,
    Parents,
    parent_links,
)
from space_map_data.extrasolar.match import GROUP_KIND
from space_map_data.extrasolar.tables import (
    GALAXY_GROUP_TABLE,
    KOURKCHI_TULLY_2017,
    KOURKCHI_TULLY_ASSOCIATIONS,
    TULLY_2015,
)
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

KT17_DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "kourkchi-tully-2017"
T15_DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "tully-2015"
KT17_NAME = "Kourkchi & Tully 2017"
T15_NAME = "Tully 2015"
KT17_SOURCE = Source(
    name=KOURKCHI_TULLY_2017,
    catalogue=GROUP_KEY[0],
    release=GROUP_KEY[1],
    home=GALAXY_GROUP_TABLE,
    kind=GROUP_KIND,
)
T15_SOURCE = Source(
    name=TULLY_2015,
    catalogue=GROUP_KEY[0],
    release=GROUP_KEY[1],
    home=GALAXY_GROUP_TABLE,
    kind=GROUP_KIND,
)
ASSOCIATION_KEY = ("pgc-association", "1pgc")
KT17_ASSOCIATIONS_SOURCE = Source(
    name=KOURKCHI_TULLY_ASSOCIATIONS,
    catalogue=ASSOCIATION_KEY[0],
    release=ASSOCIATION_KEY[1],
    home=GALAXY_GROUP_TABLE,
    kind=GROUP_KIND,
)
ASSOCIATION_CLASS = "galaxy association"
# The definition of the radius of an association.
FIRST_TURNAROUND = "first-turnaround"
# km/s. V_LS − V_h = Σ c·(cos l cos b, sin l cos b, sin b), the Sun's motion
# against the Local Sheet (Tully et al. 2008, ApJ 676, 184). A fit to KT17
# table 2 gives (−26.0, 316.9, −7.9).
LOCAL_SHEET = (-26.0, 317.0, -8.0)
# KT17 splits the Local Group (its association 2557) into the group of M 31
# and the group of the Milky Way (PGC 5064336). The galaxy list puts the
# Milky Way in the group of M 31, so the second group is part of it.
KT17_MILKY_WAY_GROUP = 5064336
# mag per unit of fractional distance error.
_MODULUS_PER_FRACTION = 5.0 / np.log(10.0)


def kt17_listing(directory: Path = KT17_DIRECTORY) -> Listing:
    """The group of each galaxy of KT17 table 3. The galaxies of the Milky
    Way's group are in the Local Group."""
    found = rows.read_lines(directory / "table3.dat.gz")
    groups = rows.integers(found, 135, 141)
    return Listing(
        KT17_NAME,
        rows.integers(found, 1, 7),
        np.where(groups == KT17_MILKY_WAY_GROUP, int(LOCAL_GROUP[2]), groups),
        rows.numbers(found, 38, 45),
        rows.numbers(found, 47, 54),
    )


def read_kt17_groups(directory: Path = KT17_DIRECTORY) -> list[Group]:
    """The groups of KT17 table 2. The Milky Way's group is no row: it is
    part of the Local Group. The Local Group counts the members of both. Its
    centre is their luminosity-weighted centre, each at its table 2 distance,
    as KT17 place a group of two parts."""
    found = rows.read_lines(directory / "table2.dat.gz")
    ra, dec = icrs(rows.numbers(found, 21, 28), rows.numbers(found, 30, 37), "galactic")
    keys = rows.integers(found, 1, 7)
    local = int(LOCAL_GROUP[2])
    milky_way = keys == KT17_MILKY_WAY_GROUP
    if milky_way.any():
        parts = milky_way | (keys == local)
        weight = 10.0 ** rows.numbers(found, 63, 67) * rows.numbers(found, 83, 87)
        x, y, z = (weight[parts, None] * unit_vectors(ra[parts], dec[parts])).sum(0)
        ra[keys == local] = np.degrees(np.arctan2(y, x)) % 360.0
        dec[keys == local] = np.degrees(np.arctan2(z, np.hypot(x, y)))
    groups = [
        Group(
            pgc=int(pgc),
            members=int(members),
            ra=float(r),
            dec=float(d),
            velocity=float(velocity),
            frame=HELIOCENTRIC,
            dispersion=float(dispersion),
            mass=float(10**log_mass),
            radius=float(radius),
        )
        for pgc, members, r, d, velocity, dispersion, log_mass, radius in zip(
            keys,
            rows.integers(found, 17, 19),
            ra,
            dec,
            rows.numbers(found, 69, 72),
            rows.numbers(found, 96, 98),
            rows.numbers(found, 112, 117),
            rows.numbers(found, 100, 104),
            strict=True,
        )
    ]
    folded = sum(g.members for g in groups if g.pgc == KT17_MILKY_WAY_GROUP)
    return [
        g._replace(members=g.members + folded) if g.pgc == local else g
        for g in groups
        if g.pgc != KT17_MILKY_WAY_GROUP
    ]


def t15_listing(directory: Path = T15_DIRECTORY) -> Listing:
    """The group and the heliocentric velocity of each galaxy of T15 table 5."""
    found = rows.read_lines(directory / "table5.dat.gz")
    ra, dec = icrs(rows.numbers(found, 9, 16), rows.numbers(found, 18, 25), "galactic")
    return Listing(
        T15_NAME,
        rows.integers(found, 1, 7),
        rows.integers(found, 111, 117),
        ra,
        dec,
        rows.numbers(found, 50, 54),
    )


# Tully et al. 2013 (AJ 146, 86), eq. 14: the adjusted velocity
# V_mod = cz [1 + ½(1 − q0) z − ⅙(2 − q0 − 3q0²) z²], z in the CMB frame,
# q0 = ½(Ωm − 2ΩΛ) for Ωm = 0.27 and ΩΛ = 0.73.
_Q0 = 0.5 * (0.27 - 2 * 0.73)


def unadjusted(velocity: np.ndarray) -> np.ndarray:
    """The CMB-frame cz in km/s of a Cosmicflows adjusted velocity V_mod."""
    target = np.asarray(velocity, float) / C
    z = target.copy()
    for _ in range(8):
        f = z * (1 + 0.5 * (1 - _Q0) * z - (2 - _Q0 - 3 * _Q0**2) * z**2 / 6)
        slope = 1 + (1 - _Q0) * z - (2 - _Q0 - 3 * _Q0**2) * z**2 / 2
        z = z - (f - target) / slope
    return z * C


def read_t15_groups(
    redshift_of: Callable[[np.ndarray], np.ndarray],
    directory: Path = T15_DIRECTORY,
) -> list[Group]:
    """The groups of T15 table 3 at a CMB-frame velocity. `redshift_of` gives
    the CMB z of galaxies by PGC number, NaN for none."""
    listing = t15_listing(directory)
    z = redshift_of(listing.galaxies)
    by_group: defaultdict[int, list[float]] = defaultdict(list)
    for key, value in zip(listing.groups.tolist(), z.tolist(), strict=True):
        if not np.isnan(value):
            by_group[key].append(value)
    found = rows.read_lines(directory / "table3.dat.gz")
    keys = rows.integers(found, 15, 21)
    median = np.array([np.median(by_group.get(k) or [np.nan]) for k in keys.tolist()])
    table = unadjusted(rows.numbers(found, 47, 51))
    logger.info(
        "%s: %d groups at the median redshift of their galaxies, %d at their"
        " table 3 velocity",
        T15_NAME,
        int(np.isfinite(median).sum()),
        int(np.isnan(median).sum()),
    )
    ra, dec = icrs(
        rows.numbers(found, 23, 30), rows.numbers(found, 32, 39), "supergalactic"
    )
    return [
        Group(
            pgc=int(pgc),
            members=int(members),
            ra=float(r),
            dec=float(d),
            velocity=float(velocity),
            frame=CMB,
            dispersion=float(dispersion),
            mass=float(mass),
            radius=float(radius),
        )
        for pgc, members, r, d, velocity, dispersion, mass, radius in zip(
            keys,
            rows.integers(found, 11, 13),
            ra,
            dec,
            np.where(np.isfinite(median), C * median, table),
            rows.numbers(found, 59, 62),
            rows.numbers(found, 75, 83),
            rows.numbers(found, 64, 68),
            strict=True,
        )
    ]


def kourkchi_tully_2017(
    membership: Membership, directory: Path = KT17_DIRECTORY
) -> GroupCatalogue:
    return GroupCatalogue(
        membership, KT17_NAME, KT17_SOURCE, partial(read_kt17_groups, directory)
    )


def tully_2015(
    membership: Membership, directory: Path = T15_DIRECTORY
) -> GroupCatalogue:
    return GroupCatalogue(
        membership,
        T15_NAME,
        T15_SOURCE,
        partial(read_t15_groups, membership.redshift_of, directory),
    )


class Association(NamedTuple):
    """An association of KT17: the 1PGC of its most luminous group, its ICRS
    centre in deg, heliocentric velocity cz in km/s, mass from the Ks
    luminosity in solar masses, its galaxies and its groups, its
    first-turnaround radius in Mpc, and its distance modulus with its error
    in mag, NaN where table 4 gives no distance."""

    pgc: int
    ra: float
    dec: float
    velocity: float
    mass: float
    members: int
    groups: tuple[int, ...]
    radius: float = np.nan
    modulus: float = np.nan
    modulus_error: float = np.nan


def heliocentric(velocity: np.ndarray, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    """The heliocentric cz of a velocity in the Local Sheet frame."""
    galactic = SkyCoord(ra=ra * u.deg, dec=dec * u.deg).galactic
    lon, lat = galactic.l.rad, galactic.b.rad
    toward = np.stack(
        [np.cos(lon) * np.cos(lat), np.sin(lon) * np.cos(lat), np.sin(lat)], axis=1
    )
    return velocity - toward @ np.array(LOCAL_SHEET)


def read_kt17_associations(directory: Path = KT17_DIRECTORY) -> list[Association]:
    """The associations of KT17 table 4 with their groups of table 2. The
    Milky Way's group counts as the Local Group."""
    groups = rows.read_lines(directory / "table2.dat.gz")
    keys = rows.integers(groups, 1, 7)
    keys = np.where(keys == KT17_MILKY_WAY_GROUP, int(LOCAL_GROUP[2]), keys)
    of: dict[int, set[int]] = defaultdict(set)
    sizes: dict[int, int] = defaultdict(int)
    for key, association, members in zip(
        keys, rows.integers(groups, 9, 15), rows.integers(groups, 17, 19), strict=True
    ):
        of[int(association)].add(int(key))
        sizes[int(association)] += int(members)
    found = rows.read_lines(directory / "table4.dat")
    ra, dec = icrs(
        rows.numbers(found, 9, 16), rows.numbers(found, 18, 25), "supergalactic"
    )
    velocity = heliocentric(rows.numbers(found, 33, 36), ra, dec)
    return [
        Association(
            int(pgc),
            float(r),
            float(d),
            float(v),
            float(10**log_mass),
            sizes[int(pgc)],
            tuple(sorted(of[int(pgc)])),
            float(radius),
            float(modulus),
            float(modulus_error),
        )
        for pgc, r, d, v, log_mass, radius, modulus, modulus_error in zip(
            rows.integers(found, 1, 7),
            ra,
            dec,
            velocity,
            rows.numbers(found, 53, 58),
            rows.numbers(found, 47, 51),
            5.0 * np.log10(rows.numbers(found, 38, 42)) + 25.0,
            _MODULUS_PER_FRACTION * rows.numbers(found, 44, 45) / 100.0,
            strict=True,
        )
    ]


@dataclass
class AssociationCatalogue:
    """The associations of KT17 with two or more groups that mint."""

    membership: Membership
    directory: Path = KT17_DIRECTORY
    source: Source = KT17_ASSOCIATIONS_SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    _found: list[Association] = field(default_factory=list)

    def _minted(self) -> list[Association]:
        """The associations that mint, each with its groups that mint."""
        if not self._found:
            every = read_kt17_associations(self.directory)
            minted = set(self.membership.minted().tolist())
            for association in every:
                kept = tuple(g for g in association.groups if g in minted)
                if len(kept) >= 2:
                    self._found.append(association._replace(groups=kept))
            logger.info(
                "%s: %d of %d associations have two or more groups that mint",
                self.source.name,
                len(self._found),
                len(every),
            )
        return self._found

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = self._minted()
        ra = np.array([a.ra for a in found], float)
        dec = np.array([a.dec for a in found], float)
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": [str(a.pgc) for a in found],
                    "mint": np.ones(len(found), bool),
                    "match_ra": ra,
                    "match_dec": dec,
                    "name": self.membership.names(
                        idents,
                        np.array([a.pgc for a in found], np.int64),
                        rows.ASSOCIATION,
                    ),
                    "class": [ASSOCIATION_CLASS] * len(found),
                    "ra": ra,
                    "dec": dec,
                    "z": rows.redshift(np.array([a.velocity for a in found], float)),
                    "z_frame": [HELIOCENTRIC] * len(found),
                    "member_count": [a.members for a in found],
                    "distance_modulus": [a.modulus for a in found],
                    "distance_modulus_error": [a.modulus_error for a in found],
                    "mass": [a.mass for a in found],
                    "mass_definition": [LUMINOSITY_MASS] * len(found),
                    **rows.radius(
                        np.array([a.radius for a in found], float), FIRST_TURNAROUND
                    ),
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        """Each group that mints, under its association."""
        children = [(g, a.pgc) for a in self._minted() for g in a.groups]
        links = parent_links(
            GROUP_KEY,
            [str(g) for g, _ in children],
            ASSOCIATION_KEY,
            [str(a) for _, a in children],
        )
        return [Parents(f"{self.source.name} groups", links)]
