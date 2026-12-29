"""Matching by position between catalogues.

A matcher sees each row that no catalogue id links to a known object. Its
candidates are the registry positions, and the positions that earlier sources
of the same ingest gave, within a search radius of the row. The radius comes
from the row's position error and size, and from `reach`, the largest error
and size of a candidate, never from the cell. The matcher scores each pair:
lower is better, and NaN rejects the pair. Each row then takes at most one
candidate and each candidate at most one row, by best score, mutually.

A galaxy also has a redshift and an extent (`GalaxyMatcher`). A row at a
galaxy's centre and redshift is that galaxy. A row inside its ellipse at its
redshift, but off the centre, is a part of it and mints nothing. A row at
another redshift is another galaxy, in front of it or behind it. So is a
spectrum above the redshift that the galaxy's measured distance allows
(`distance.redshift_limit`), also when its id linked it to the galaxy before.

Between releases of one catalogue (Gaia DR3 to DR4) a position match is not
certain enough to keep an ID. That ingest gives the new release no matcher.
Its rows claim the old release's ids from the release's own cross-matches and
neighbourhood table, so only a certain match keeps an old ID. The old release
is not ingested again, so an old ID that no row claims has no row left and
retires. This needs no code beyond claims.
"""

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.cosmology import C

# The kind of a system node. It sits at the position of its primary star.
SYSTEM_KIND = "system"
# The kind of a galaxy. Its point is one chosen place inside it.
GALAXY_KIND = "galaxy"
# The kind of a group or a cluster of galaxies. Its point is its centre.
GROUP_KIND = "galaxy group"
# The kind of a star cluster or an association. Its point is its centre.
CLUSTER_KIND = "star cluster"
# The kind of a nebula. Its point is its centre, or a chosen point of a big
# one.
NEBULA_KIND = "nebula"
# The kind of the central black hole of a galaxy. Its point is its galaxy's.
BLACK_HOLE_KIND = "black hole"
# The kind of an ultraluminous X-ray source candidate. Its point is its own.
ULX_KIND = "ultraluminous X-ray source"
# These kinds agree only with their own kind, also against a missing kind: a
# star at the point of such an object is not that object.
EXCLUSIVE_KINDS = (
    SYSTEM_KIND,
    GALAXY_KIND,
    GROUP_KIND,
    CLUSTER_KIND,
    NEBULA_KIND,
    BLACK_HOLE_KIND,
    ULX_KIND,
)


def _unknown() -> np.ndarray:
    return np.zeros(0)


@dataclass
class Pairs:
    """Candidate pairs. Errors, sizes, magnitudes, redshifts, distances and
    shapes are NaN where unknown. A shape or distance column left empty is
    unknown for every pair."""

    # Arcsec between the two positions at sky.GAIA_EPOCH.
    separation: np.ndarray
    row_error: np.ndarray
    row_size: np.ndarray
    row_mag: np.ndarray
    row_kind: pa.Array
    key_error: np.ndarray
    key_size: np.ndarray
    key_mag: np.ndarray
    key_kind: pa.Array
    row_z: np.ndarray = field(default_factory=_unknown)
    key_z: np.ndarray = field(default_factory=_unknown)
    # The largest redshift that a side's measured distance allows.
    row_z_limit: np.ndarray = field(default_factory=_unknown)
    key_z_limit: np.ndarray = field(default_factory=_unknown)
    # The key's ellipse. Its semi-major axis is `key_size`. Its angle is of
    # that axis, in degrees from north through east.
    key_axis_ratio: np.ndarray = field(default_factory=_unknown)
    key_position_angle: np.ndarray = field(default_factory=_unknown)
    # The position angle in degrees of the row as seen from the key.
    bearing: np.ndarray = field(default_factory=_unknown)
    # The measured distance moduli and their errors. Only the claims of
    # `places.Namesakes` give them; the engine's pairs leave them empty.
    row_modulus: np.ndarray = field(default_factory=_unknown)
    row_modulus_error: np.ndarray = field(default_factory=_unknown)
    key_modulus: np.ndarray = field(default_factory=_unknown)
    key_modulus_error: np.ndarray = field(default_factory=_unknown)

    def __post_init__(self) -> None:
        n = self.separation.size
        for name in (
            "row_z",
            "key_z",
            "row_z_limit",
            "key_z_limit",
            "key_axis_ratio",
            "key_position_angle",
            "bearing",
            "row_modulus",
            "row_modulus_error",
            "key_modulus",
            "key_modulus_error",
        ):
            if not getattr(self, name).size:
                setattr(self, name, np.full(n, np.nan))


class Matcher(Protocol):
    def radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        """The search radius in arcsec of rows with this error and size."""
        ...

    def key_radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        """The radius in arcsec around candidates with this error and size
        inside which they also find rows; 0 for none."""
        ...

    def score(self, pairs: Pairs) -> np.ndarray:
        """A score for each pair, lower is better; NaN rejects the pair."""
        ...

    def parts(self, pairs: Pairs) -> np.ndarray:
        """Whether the row of each pair is a part of the candidate. A row
        that keeps no pair and is a part of one mints nothing."""
        ...

    def keeps(self, row_z: np.ndarray, key_z_limit: np.ndarray) -> np.ndarray:
        """Whether each row that its id links to an object stays there, by
        the row's redshift and the object's redshift limit. A row that does
        not is free, and goes to the matcher."""
        ...


def kinds_agree(
    row: pa.Array, key: pa.Array, kinds: frozenset[tuple[str, str]] = frozenset()
) -> np.ndarray:
    """Whether the kinds of each pair agree: equal, or a pair of `kinds`, or
    one missing, unless one side is of EXCLUSIVE_KINDS."""
    agree = pc.equal(row, key)
    if kinds:
        joined = pc.binary_join_element_wise(row, key, "\0")
        allowed = pa.array(["\0".join(pair) for pair in kinds])
        agree = pc.or_(agree, pc.is_in(joined, value_set=allowed))
    # A null comparison means a kind is missing.
    agree = agree.fill_null(True)
    exclusive = pa.array(EXCLUSIVE_KINDS)
    own = pc.or_(pc.is_in(row, value_set=exclusive), pc.is_in(key, value_set=exclusive))
    same = pc.equal(row, key).fill_null(False)
    agree = pc.and_(agree, pc.or_(pc.invert(own), same))
    return agree.to_numpy(zero_copy_only=False)


@dataclass(frozen=True)
class PositionMatcher:
    """Distance over the combined error and size, plus magnitude agreement.

    Errors and sizes are in arcsec; a size is the radius of the object's
    extent. A pair farther than `near_sigma` and than `near_arcsec` must have
    a magnitude on both sides.
    """

    n_sigma: float = 5.0
    near_sigma: float = 3.0
    near_arcsec: float = 0.0
    # The smallest error that either side counts.
    min_error: float = 0.1
    reach: float = 1.0
    max_mag_diff: float = 1.0
    # The expected row magnitude minus the candidate magnitude.
    mag_offset: float = 0.0
    mag_sigma: float = 0.3
    # (row kind, candidate kind) pairs that agree, beside equal kinds. A pair
    # with a kind missing on either side agrees, unless one side is of
    # EXCLUSIVE_KINDS.
    kinds: frozenset[tuple[str, str]] = frozenset()

    def _error(self, error: np.ndarray) -> np.ndarray:
        return np.fmax(error, self.min_error)

    def radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        extent = np.hypot(self._error(error), np.nan_to_num(size))
        return self.n_sigma * np.hypot(extent, self.reach)

    def key_radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        return np.zeros(error.size)

    def score(self, pairs: Pairs) -> np.ndarray:
        error = np.hypot(self._error(pairs.row_error), self._error(pairs.key_error))
        size = np.hypot(np.nan_to_num(pairs.row_size), np.nan_to_num(pairs.key_size))
        sigma = pairs.separation / np.hypot(error, size)
        mag_diff = np.abs(pairs.row_mag - pairs.key_mag - self.mag_offset)
        both_mags = np.isfinite(mag_diff)
        ok = sigma <= self.n_sigma
        ok &= ~both_mags | (mag_diff <= self.max_mag_diff)
        near = (sigma <= self.near_sigma) | (pairs.separation <= self.near_arcsec)
        ok &= near | both_mags
        ok &= kinds_agree(pairs.row_kind, pairs.key_kind, self.kinds)
        mag_term = np.where(both_mags, (mag_diff / self.mag_sigma) ** 2, 0)
        return np.where(ok, sigma**2 + mag_term, np.nan)

    def parts(self, pairs: Pairs) -> np.ndarray:
        return np.zeros(pairs.separation.size, bool)

    def keeps(self, row_z: np.ndarray, key_z_limit: np.ndarray) -> np.ndarray:
        return np.ones(row_z.size, bool)


# km/s. The largest velocity difference of two redshifts of one galaxy. Of
# DESI and SDSS spectra within 1.5″, 0.44% differ by more than 200 km/s,
# 0.31% by more than 300 and 0.25% by more than 1,000 (p99 138 km/s).
Z_TOLERANCE = 300.0
# arcsec. The smallest position error of a catalogue galaxy.
MIN_GALAXY_ERROR = 1.0


@dataclass(frozen=True)
class GalaxyMatcher:
    """A galaxy by its centre, its redshift and its ellipse.

    A pair matches when the row is within `n_sigma` of the combined position
    error and the redshifts agree within `z_tolerance` km/s, or one is
    unknown. A pair with a combined error over `blind_error` arcsec needs two
    redshifts that agree. Two known redshifts that do not agree are two
    galaxies. With `find_parts`, a row is a part of the candidate when it is
    inside the candidate's ellipse, scaled by `ellipse`, with two redshifts
    within `part_z_tolerance` (`z_tolerance` when not given), or when it
    matches the candidate within `twin_radius` and keeps no pair: another row
    holds the galaxy, as when a catalogue lists one galaxy twice. An ellipse
    with no axis ratio or angle is a circle. A galaxy agrees only with a
    galaxy.

    With `limited`, a pair never matches when a redshift is above the other
    side's limit, and a row with such a redshift leaves the object that its
    id linked it to (`keeps`). This is for the spectra of a survey: a fibre
    on a faint galaxy can take the light of another behind it. A catalogue's
    row names its galaxy, so it stays, and the merge leaves its redshift out
    (`tables.REDSHIFT`).

    With `extent_share`, a pair also matches out to that share of the smaller
    of its two extents (of the one extent, when a side has none), with two
    redshifts that agree: catalogues put the centre of a galaxy that covers
    degrees of sky at places that differ by a part of its extent. Such a pair
    scores after every pair within the position error.

    With `distance_share`, a pair also matches out to that share of the
    smaller of its two extents, both known, with two measured distances that
    agree within `n_sigma` of their combined error and no two redshifts that
    disagree: a catalogue can misplace a dwarf by more than its extent. Such
    a pair scores after every pair of `extent_share`, whatever the redshifts.
    """

    n_sigma: float = 3.0
    min_error: float = MIN_GALAXY_ERROR
    # The largest position error of a candidate, in arcsec.
    reach: float = 1.0
    z_tolerance: float = Z_TOLERANCE
    blind_error: float = np.inf
    find_parts: bool = False
    ellipse: float = 1.0
    # arcsec. NED-LVS rows that SIMBAD links to a HECATE galaxy sit within
    # 3.2″ of it (p95). A row 10–30″ from a taken galaxy with no ellipse is
    # mostly a neighbour at its redshift (1,510 NED-LVS rows).
    twin_radius: float = 4.0
    # km/s. A spectrum off the centre carries the galaxy's rotation.
    part_z_tolerance: float | None = None
    extent_share: float = 0.0
    distance_share: float = 0.0
    limited: bool = False

    def _error(self, error: np.ndarray) -> np.ndarray:
        return np.fmax(error, self.min_error)

    def radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        found = self.n_sigma * np.hypot(self._error(error), self.reach)
        return np.fmax(found, self._share * size)

    def key_radius(self, error: np.ndarray, size: np.ndarray) -> np.ndarray:
        # The radius of a row finds every candidate with a smaller reach.
        least = self.n_sigma * np.hypot(self.min_error, self.reach)
        extent = np.nan_to_num(self._share * size)
        extent[extent <= least] = 0
        if not self.find_parts:
            return extent
        return np.fmax(extent, np.nan_to_num(self.ellipse * size))

    @property
    def _share(self) -> float:
        """The largest share of an extent that a pair can match within."""
        return max(self.extent_share, self.distance_share)

    def _velocity(self, pairs: Pairs) -> np.ndarray:
        """km/s between the two redshifts, NaN where one is unknown."""
        mean = 1 + (pairs.row_z + pairs.key_z) / 2
        return C * np.abs(pairs.row_z - pairs.key_z) / mean

    def score(self, pairs: Pairs) -> np.ndarray:
        error = np.hypot(self._error(pairs.row_error), self._error(pairs.key_error))
        sigma = pairs.separation / error
        velocity = self._velocity(pairs)
        near = sigma <= self.n_sigma
        ok = near & ~(velocity > self.z_tolerance)
        ok &= (error <= self.blind_error) | (velocity <= self.z_tolerance)
        extent = self.extent_share * np.fmin(pairs.row_size, pairs.key_size)
        inside = ~near & (pairs.separation <= extent)
        inside &= velocity <= self.z_tolerance
        # NaN where either extent is unknown.
        far = self.distance_share * np.minimum(pairs.row_size, pairs.key_size)
        with np.errstate(invalid="ignore", divide="ignore"):
            apart = np.abs(pairs.row_modulus - pairs.key_modulus) / np.hypot(
                pairs.row_modulus_error, pairs.key_modulus_error
            )
        placed = ~near & ~inside & (pairs.separation <= far)
        placed &= (apart <= self.n_sigma) & ~(velocity > self.z_tolerance)
        ok |= inside | placed
        ok &= self.keeps(pairs.row_z, pairs.key_z_limit)
        ok &= self.keeps(pairs.key_z, pairs.row_z_limit)
        ok &= kinds_agree(pairs.row_kind, pairs.key_kind)
        z_term = np.nan_to_num(velocity / self.z_tolerance) ** 2
        with np.errstate(invalid="ignore", divide="ignore"):
            # With its redshift term of at most 1, a pair within the position
            # error scores at most n_sigma² + 1, one of `extent_share` at most
            # n_sigma² + 3, and one of `distance_share` above that.
            place = np.select(
                [inside, placed],
                [
                    self.n_sigma**2 + 1 + (pairs.separation / extent) ** 2,
                    self.n_sigma**2 + 3 + (pairs.separation / far) ** 2,
                ],
                sigma**2,
            )
        return np.where(ok, place + z_term, np.nan)

    def parts(self, pairs: Pairs) -> np.ndarray:
        if not self.find_parts:
            return np.zeros(pairs.separation.size, bool)
        oriented = np.isfinite(pairs.key_axis_ratio) & np.isfinite(
            pairs.key_position_angle
        )
        ratio = np.where(oriented, pairs.key_axis_ratio, 1)
        angle = np.radians(
            np.where(oriented, pairs.bearing - pairs.key_position_angle, 0)
        )
        major = self.ellipse * pairs.key_size
        along = pairs.separation * np.cos(angle) / major
        across = pairs.separation * np.sin(angle) / (major * ratio)
        inside = along**2 + across**2 <= 1
        tolerance = (
            self.z_tolerance if self.part_z_tolerance is None else self.part_z_tolerance
        )
        same_z = (self._velocity(pairs) <= tolerance) & self.keeps(
            pairs.row_z, pairs.key_z_limit
        )
        centre = np.isfinite(self.score(pairs)) & (pairs.separation <= self.twin_radius)
        return (inside & same_z & kinds_agree(pairs.row_kind, pairs.key_kind)) | centre

    def keeps(self, row_z: np.ndarray, key_z_limit: np.ndarray) -> np.ndarray:
        return ~(self.limited & (row_z > key_z_limit))


def assign(row: np.ndarray, key: np.ndarray, score: np.ndarray) -> np.ndarray:
    """The pairs to keep: each row and each key at most once, best score first.

    Pairs are ordered by (score, row, key). A pair is kept when it comes first
    for both its row and its key among the pairs left; the rows and keys it
    takes then leave. This gives the same pairs as a greedy pass in that order.
    Returns indexes into the inputs.
    """
    usable = np.flatnonzero(np.isfinite(score))
    alive = usable[np.lexsort((key[usable], row[usable], score[usable]))]
    kept = []
    while alive.size:
        best = np.zeros(alive.size, bool)
        _, first_of_row = np.unique(row[alive], return_index=True)
        best[first_of_row] = True
        first_of_key = np.zeros(alive.size, bool)
        first_of_key[np.unique(key[alive], return_index=True)[1]] = True
        taken = alive[best & first_of_key]
        kept.append(taken)
        alive = alive[
            ~np.isin(row[alive], row[taken]) & ~np.isin(key[alive], key[taken])
        ]
    return np.sort(np.concatenate(kept)) if kept else np.zeros(0, np.int64)


def excluded_pairs(rows: np.ndarray, keys: np.ndarray, exclude: pa.Array) -> np.ndarray:
    """Whether each pair of a row and a key has the key in the row's list.

    `exclude` holds a list of keys for each row, or null.
    """
    owner = pc.list_parent_indices(exclude).to_numpy()
    banned = pc.list_flatten(exclude).to_numpy(zero_copy_only=False)
    if not banned.size:
        return np.zeros(rows.size, bool)
    values, codes = np.unique(np.concatenate([banned, keys]), return_inverse=True)
    wanted = owner.astype(np.int64) * values.size + codes[: banned.size]
    found = rows.astype(np.int64) * values.size + codes[banned.size :]
    return np.isin(found, wanted)
