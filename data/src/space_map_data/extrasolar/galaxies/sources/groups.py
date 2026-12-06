"""The groups of galaxies that Kourkchi & Tully 2017, Tully 2015 and
Cosmicflows-4 share.

The three catalogues name a group by the PGC number of its dominant galaxy
(1PGC), so one key gives one group ID (`GROUP_KEY`). A galaxy takes the group
of the first catalogue in `Membership.listings` that lists it: Kourkchi &
Tully 2017 within 3,500 km/s, then Tully 2015 for the 2MASS galaxies, then
Cosmicflows-4. The first catalogue decides also when it puts the galaxy in a
group of one. A group mints when two or more galaxies take it. Each
catalogue then gives rows only for the groups that mint, and the parents of
only the galaxies that it gives a group.

The catalogues put the centre of one group up to tens of degrees apart
(Cosmicflows-4 puts the Virgo cluster's 40° from M 87), and the engine finds a
group's ID by its key only near the row. So every row of a group stages at
one point (`Membership.staging`): its dominant galaxy, else its member with
the smallest PGC number. Each row keeps its catalogue's centre as its data.

A group's row links SIMBAD's object of the group (`Membership.simbad_groups`),
which brings its Wikidata item. The row names the group after its dominant
galaxy, the brightest one ("NGC 4697 Group"), by the name that the galaxy
has in the registry: the galaxy catalogues' name of it, else SIMBAD's main
identifier. A galaxy with a survey designation only names no group
(`rows.group_name`). Such a group takes its 1PGC, the designation that its
catalogue gives it ("LEDA 1181248 Group"). A Wikidata label comes first.
"""

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import astropy.units as u
import numpy as np
import pyarrow as pa
from astropy.coordinates import SkyCoord

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    PGC,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.tree import (
    CMB,
    HELIOCENTRIC,
    Parents,
    parent_links,
    place_children,
)
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import find_sorted, floats, map_sorted

logger = logging.getLogger(__name__)

# The key of a group: the PGC number of its dominant galaxy.
GROUP_KEY = ("pgc-group", "1pgc")
MIN_MEMBERS = 2


class Listing(NamedTuple):
    """The group key and the ICRS position in deg of each galaxy of one
    catalogue, by PGC number, and its heliocentric cz in km/s where the
    catalogue gives one."""

    name: str
    galaxies: np.ndarray
    groups: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    velocity: np.ndarray | None = None


def _empty(dtype: type) -> np.ndarray:
    return np.zeros(0, dtype)


@dataclass
class Membership:
    """The groups of the galaxies of several catalogues, first listing
    first. Each listing is read once, at the first call."""

    listings: Sequence[Callable[[], Listing]]
    # SIMBAD's (child, parent) links of the galaxies of these oids to their
    # groups (`idents.group_parents`). None: no SIMBAD group objects.
    simbad_parents: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]] | None = None
    _read: list[Listing] = field(default_factory=list)
    # One entry per galaxy, sorted by PGC number: its group and its listing.
    _galaxies: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    _groups: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    _by: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    # The sorted keys that mint, and the staging point of each.
    _minted: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    _ra: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    _dec: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    # The place of each galaxy: ra, dec and heliocentric z.
    _places: pa.Table = field(default_factory=lambda: pa.table({}))
    # The SIMBAD object of each minted key, 0 for none.
    _objects: np.ndarray | None = None
    # The CMB z of the galaxies by sorted PGC number, as the galaxy
    # catalogues give them (`set_redshifts`).
    _z_pgc: np.ndarray | None = None
    _z: np.ndarray = field(default_factory=lambda: _empty(np.float64))
    # The galaxy catalogues' names of the galaxies by sorted PGC number
    # (`set_names`).
    _name_pgc: np.ndarray = field(default_factory=lambda: _empty(np.int64))
    _names: list[str] = field(default_factory=list)

    def _load(self) -> None:
        if self._read:
            return
        self._read = [listing() for listing in self.listings]

        def joined(name: str, dtype: type) -> np.ndarray:
            return np.concatenate(
                [_empty(dtype), *(getattr(r, name) for r in self._read)]
            )

        by = np.repeat(
            np.arange(len(self._read)), [r.galaxies.size for r in self._read]
        )
        # np.unique keeps the first of each galaxy, and the listings come in order.
        self._galaxies, first = np.unique(
            joined("galaxies", np.int64), return_index=True
        )
        self._groups, self._by = joined("groups", np.int64)[first], by[first]
        ra, dec = joined("ra", np.float64)[first], joined("dec", np.float64)[first]
        velocity = np.concatenate(
            [
                _empty(np.float64),
                *(
                    np.full(r.galaxies.size, np.nan)
                    if r.velocity is None
                    else r.velocity
                    for r in self._read
                ),
            ]
        )[first]
        self._places = pa.table({"ra": ra, "dec": dec, "z": rows.redshift(velocity)})
        keys, member, sizes = np.unique(
            self._groups, return_index=True, return_counts=True
        )
        big = sizes >= MIN_MEMBERS
        self._minted = keys[big]
        # The dominant galaxy, else the member with the smallest PGC number.
        at = find_sorted(self._galaxies, self._minted)
        at = np.where(at >= 0, at, member[big])
        self._ra, self._dec = ra[at], dec[at]
        for index, listing in enumerate(self._read):
            taken = self._by == index
            logger.info(
                "%s: %d of %d galaxies take their group here, %d of them in a group"
                " that mints",
                listing.name,
                int(taken.sum()),
                listing.galaxies.size,
                int(np.isin(self._groups[taken], self._minted).sum()),
            )
        logger.info(
            "Galaxy groups: %d of %d keys have %d or more galaxies and mint",
            self._minted.size,
            keys.size,
            MIN_MEMBERS,
        )

    def set_redshifts(self, pgc: np.ndarray, z: np.ndarray) -> None:
        """Set the CMB z of the galaxies of PGC numbers `pgc`, before any
        group catalogue reads its groups."""
        order = np.argsort(pgc, kind="stable")
        self._z_pgc, self._z = pgc[order], z[order]

    def redshift_of(self, pgc: np.ndarray) -> np.ndarray:
        """The CMB z of each galaxy of `pgc`, NaN where no catalogue gives one.
        Raises RuntimeError before `set_redshifts`."""
        if self._z_pgc is None:
            raise RuntimeError("the galaxies' redshifts are not set")
        return map_sorted(self._z_pgc, self._z, pgc, np.nan)

    def set_names(self, pgc: np.ndarray, names: Sequence[str]) -> None:
        """Set the galaxy catalogues' names of the galaxies of PGC numbers
        `pgc`, before any group catalogue reads its groups."""
        order = np.argsort(pgc, kind="stable")
        self._name_pgc = pgc[order]
        self._names = [names[at] for at in order.tolist()]

    def names(self, idents: Idents, keys: np.ndarray, kind: str) -> list[str | None]:
        """The name of the group or association (`kind` of `rows.group_name`)
        of each key, after its dominant galaxy. The galaxy's names are the
        galaxy catalogues' name of it, SIMBAD's main identifier and the key,
        its PGC number."""
        held = find_sorted(self._name_pgc, keys).tolist()
        simbad = idents.main_ids(idents.oid_of(keys))
        return [
            rows.group_name(
                [self._names[at] if at >= 0 else None, main_id, f"PGC {key}"], kind
            )
            for key, at, main_id in zip(keys.tolist(), held, simbad, strict=True)
        ]

    def minted(self) -> np.ndarray:
        """The sorted keys of the groups that mint."""
        self._load()
        return self._minted

    def simbad_groups(self, idents: Idents, keys: np.ndarray) -> np.ndarray:
        """SIMBAD's object of each group of `keys`, 0 for none. It is the
        group that SIMBAD's hierarchy gives as the parent of more than half of
        the key's galaxies that have a SIMBAD object, and of more than half of
        its own children among the listed galaxies. Of two such groups, the
        one with more of the key's galaxies wins; a tie gives none. `idents`
        gives the galaxies' objects by PGC number."""
        self._load()
        if self._objects is None:
            self._objects = self._simbad_groups(idents)
        return map_sorted(self._minted, self._objects, keys, 0)

    def _simbad_groups(self, idents: Idents) -> np.ndarray:
        out = np.zeros(self._minted.size, np.int64)
        keep = np.isin(self._groups, self._minted)
        oid = idents.oid_of(self._galaxies[keep])
        key = self._groups[keep][oid > 0]
        oid = oid[oid > 0]
        if self.simbad_parents is None or not oid.size:
            return out
        child, parent = self.simbad_parents(oid)
        keys_of: dict[int, set[int]] = {}
        for galaxy, group in zip(oid.tolist(), key.tolist()):
            keys_of.setdefault(galaxy, set()).add(group)
        with_object = Counter(key.tolist())
        votes: Counter[tuple[int, int]] = Counter()
        reach: Counter[int] = Counter()
        for galaxy, group_object in zip(child.tolist(), parent.tolist()):
            reach[group_object] += 1
            for group in keys_of.get(galaxy, ()):
                votes[group, group_object] += 1
        best: dict[int, list[tuple[int, int]]] = {}
        for (group, group_object), count in votes.items():
            if 2 * count > with_object[group] and 2 * count > reach[group_object]:
                best.setdefault(group, []).append((count, group_object))
        for group, found in best.items():
            found.sort(reverse=True)
            if len(found) == 1 or found[0][0] > found[1][0]:
                out[np.searchsorted(self._minted, group)] = found[0][1]
        logger.info(
            "SIMBAD: %d of %d groups that mint have an object of their own",
            int((out > 0).sum()),
            out.size,
        )
        return out

    def staging(self, keys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The point where each group of `keys` stages, NaN for a key that
        does not mint."""
        self._load()
        return (
            map_sorted(self._minted, self._ra, keys, np.nan),
            map_sorted(self._minted, self._dec, keys, np.nan),
        )

    def listed(self, places: pa.Table) -> tuple[np.ndarray, np.ndarray]:
        """The PGC number of the listed galaxy at each of `places` (as
        `Parents.places`) and the key of its group, 0 where none."""
        self._load()
        z = np.full(self._galaxies.size, np.nan)
        frame = np.full(self._galaxies.size, HELIOCENTRIC, object)
        if self._z_pgc is not None:
            z = self.redshift_of(self._galaxies)
            frame[np.isfinite(z)] = CMB
        # A listing's own velocity has errors of thousands of km/s (T15 gives
        # PGC 42052 20,000 km/s, HECATE 13,233), so the galaxy catalogues' z
        # comes first.
        listing = floats(self._places, "z")
        galaxies = pa.table(
            {
                "ra": self._places["ra"],
                "dec": self._places["dec"],
                "z": np.where(np.isfinite(z), z, listing),
                "id": pa.array(self._galaxies),
                "z_frame": pa.array(frame.tolist(), pa.string()),
            }
        )
        pgc = place_children(places, galaxies, np.zeros(0, np.int64))
        return pgc, map_sorted(self._galaxies, self._groups, pgc, 0)

    def parents(self, name: str) -> list[Parents]:
        """The parents that the listing `name` gives: its galaxies that take
        their group from it, in a group that mints. A galaxy whose PGC
        number no ID holds is the galaxy at its place: NED-LVS names that
        SIMBAD lacks give an ID no PGC number."""
        self._load()
        (at,) = [at for at, listing in enumerate(self._read) if listing.name == name]
        keep = (self._by == at) & np.isin(self._groups, self._minted)
        links = parent_links(
            PGC,
            [str(pgc) for pgc in self._galaxies[keep]],
            GROUP_KEY,
            [str(key) for key in self._groups[keep]],
        )
        places = self._places.filter(pa.array(keep))
        return [Parents(f"{name} groups", links, places=places)]


class Group(NamedTuple):
    """A group of a catalogue. The centre is in deg, the velocity cz in km/s
    in `frame`, the dispersion in km/s, the mass from the Ks luminosity in
    solar masses, the modulus in mag, the second-turnaround radius in Mpc.
    NaN where the catalogue gives none."""

    pgc: int
    members: int
    ra: float
    dec: float
    velocity: float
    frame: str
    dispersion: float = np.nan
    mass: float = np.nan
    modulus: float = np.nan
    modulus_error: float = np.nan
    radius: float = np.nan


# The definitions of the mass and of the radius of `Group`.
LUMINOSITY_MASS = "luminosity"
SECOND_TURNAROUND = "second-turnaround"


@dataclass
class GroupCatalogue:
    """The groups of one catalogue that mint, staged where `membership`
    stages them."""

    membership: Membership
    # The name of the catalogue's listing in `membership`.
    name: str
    source: Source
    read: Callable[[], list[Group]]
    families: frozenset[str] = GALAXY_FAMILIES

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        every = self.read()
        keys = np.array([g.pgc for g in every], np.int64)
        keep = np.isin(keys, self.membership.minted())
        found = [g for g, kept in zip(every, keep, strict=True) if kept]
        logger.info(
            "%s: %d of %d groups mint or join one", self.name, len(found), len(every)
        )
        match_ra, match_dec = self.membership.staging(keys[keep])

        def values(name: str) -> np.ndarray:
            return np.array([getattr(g, name) for g in found], float)

        mass = values("mass")
        velocity = values("velocity")
        objects = self.membership.simbad_groups(idents, keys[keep])
        columns = {
            "catalogue_id": [str(g.pgc) for g in found],
            "mint": np.ones(len(found), bool),
            "match_ra": match_ra,
            "match_dec": match_dec,
            "links": pa.array(
                [
                    [dict(zip(CROSS_ID.names, (*SIMBAD_OID, str(oid))))]
                    if oid
                    else None
                    for oid in objects.tolist()
                ],
                pa.list_(CROSS_ID),
            ),
            "name": self.membership.names(idents, keys[keep], rows.GROUP),
            "class": [rows.GROUP_CLASS] * len(found),
            "ra": values("ra"),
            "dec": values("dec"),
            "z": rows.redshift(velocity),
            "z_frame": [
                None if np.isnan(v) else g.frame for g, v in zip(found, velocity)
            ],
            "member_count": [g.members for g in found],
            # A catalogue gives a group of one galaxy a dispersion of 0.
            "velocity_dispersion": np.where(
                values("members") > 1, values("dispersion"), np.nan
            ),
            "mass": mass,
            "mass_definition": [None if np.isnan(m) else LUMINOSITY_MASS for m in mass],
            "distance_modulus": values("modulus"),
            "distance_modulus_error": values("modulus_error"),
            **rows.radius(values("radius"), SECOND_TURNAROUND),
        }
        held = set(rows.schema(self.source).names)
        return [
            rows.staged(
                self.source,
                {name: column for name, column in columns.items() if name in held},
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return self.membership.parents(self.name)


def icrs(lon: np.ndarray, lat: np.ndarray, frame: str) -> tuple[np.ndarray, np.ndarray]:
    """ICRS ra and dec in deg of Galactic or supergalactic coordinates in deg."""
    if frame == "galactic":
        coords = SkyCoord(l=lon * u.deg, b=lat * u.deg, frame=frame)
    else:
        coords = SkyCoord(sgl=lon * u.deg, sgb=lat * u.deg, frame=frame)
    found = coords.icrs
    return np.asarray(found.ra.deg, float), np.asarray(found.dec.deg, float)
