"""The level-1 shape of a galaxy: a thick disc and a bulge, or a spheroid.

The `gx` tree serves it in a side file per node (`gx/shape`). The size, the
axis ratio, the position angle, the inclination and the type are measured
(Redshift). The disc thickness and the bulge are relations by broad type.
The thickness and the bulge share are each a median with its 16th to 84th
percentiles, and each galaxy draws its own from a split normal through the
three, by a hash of its ID; h / z0 is drawn in log:

- Thickness h_z / h_R = z0 / (2 h), z0 the sech² scale height, from the r-band
  h / z0 of Bizyaev et al. 2014 (ApJ 787, 24) table 4, by the catalogue's own
  type: S0 and Sab from its SA (2.27, 1.80 to 3.15; 413 edge-ons), Sbc from SB
  (3.35, 2.32 to 4.97; 1,835), Scd from SC and SD (3.72, 2.39 to 5.68; 3,368),
  Im from IR (4.23, 3.03 to 6.10; 101), no type from all (3.45, 2.28 to 5.39;
  5,733).
- Bulge share: B/T at 3.6 µm, the bulge's fraction of the total model flux
  in the decompositions of quality 5 of Salo et al. 2015 (ApJS 219, 4) table
  7, 0 in a model with no bulge, by the mean T of Buta et al. 2015 (ApJS 217,
  32): S0 0.23 (0 to 0.45; 207), Sab 0.069 (0 to 0.21; 174), Sbc 0.011 (0
  to 0.11; 217), Scd 0 (0 to 0.009; 469), Im 0 (0 to 0; 681), no type from
  all 0 (0 to 0.10; 1,810). A bar or a nucleus is its own component in
  them, so its light is in the disc here. An elliptical is all spheroid.
- Bulge Sérsic n and half-light radius over the disc scale length (Re / h):
  the medians by type of the same fits, of the models with a bulge and a
  disc whose n and Re the export takes (482; BULGE_INDEX, BULGE_RATIO). An
  elliptical is de Vaucouleurs (n = 4).

All are derived from the catalogues by
`data/scripts/derive_galaxy_structure_relations.py`.

A galaxy with a model of Salo et al. 2015 (Redshift's bulge group) takes
its own values from it, by the paper's quality flag (its Table 5):

- Quality 5: B/T, n and Re / h.
- Quality 4: B/T and n. The paper finds the multi-component parameters good
  and the disc scale lengths uncertain (near edge-on galaxies, degenerate
  discs), so Re / h, a radius over the disc's h, is the type's.
- Quality 3: none. The model is uncertain.

An n outside FITTED_INDEX is the end of a fit that failed: the row takes
the type's n and Re / h. A radius of 0 is no radius: the row takes the
type's Re / h. A model that is all bulge
gives the bulge the galaxy's half-light radius. An elliptical takes the n of
a model that is all bulge, as Salo fits ellipticals, and keeps B/T 1.

The near side of a disc is not measured for any galaxy yet: a hash of the ID
picks it. A galaxy with no inclination takes the one of its axis ratio for a
disc of its thickness (Hubble 1926). A galaxy with neither takes one from the
hash, even over the sphere, and a galaxy with no position angle takes one
from the hash too.
"""

from statistics import NormalDist

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.galaxies import brightness, cosmology
from space_map_data.utils.arrays import floats

# Half-light radius over scale length of an exponential profile.
EXPONENTIAL_HALF_LIGHT = 1.6783
# The broad type of a row is its index here plus 1, 0 for none.
BROAD_TYPES = ("E", "S0", "Sab", "Sbc", "Scd", "Im")
# (median, 16th, 84th percentile) by broad type, and for no type.
H_PER_Z0 = {
    "S0": (2.272, 1.804, 3.150),
    "Sab": (2.272, 1.804, 3.150),
    "Sbc": (3.351, 2.320, 4.967),
    "Scd": (3.716, 2.385, 5.676),
    "Im": (4.229, 3.026, 6.104),
}
H_PER_Z0_UNTYPED = (3.449, 2.280, 5.391)
BULGE_SHARE = {
    "E": (1.0, 1.0, 1.0),
    "S0": (0.227, 0.0, 0.447),
    "Sab": (0.069, 0.0, 0.208),
    "Sbc": (0.011, 0.0, 0.105),
    "Scd": (0.0, 0.0, 0.009),
    "Im": (0.0, 0.0, 0.0),
}
BULGE_SHARE_UNTYPED = (0.0, 0.0, 0.103)
BULGE_INDEX = {
    "E": 4.0,
    "S0": 2.224,
    "Sab": 1.353,
    "Sbc": 1.258,
    "Scd": 0.962,
    "Im": 0.748,
}
BULGE_INDEX_UNTYPED = 1.391
# An elliptical's spheroid has the galaxy's half-light radius.
BULGE_RATIO = {
    "E": EXPONENTIAL_HALF_LIGHT,
    "S0": 0.199,
    "Sab": 0.134,
    "Sbc": 0.114,
    "Scd": 0.186,
    "Im": 0.338,
}
BULGE_RATIO_UNTYPED = 0.163
# The lowest quality flags of Salo et al. 2015 whose B/T and n, and whose
# Re / h, a galaxy takes.
MEASURED_QUALITY = 4
RATIO_QUALITY = 5
# The paper shows a Sérsic fit that did not converge at n = 20 (its Fig.
# 32). Three bulges are within 5% of 20 (19.1 to 20.0), above values that
# stop at 18.2. One is 0.017, a third of the next lowest (0.052).
FITTED_INDEX = (0.03, 19.0)


# Flag bits.
NEAR_SIDE_MEASURED = 1
THICKNESS_MEASURED = 2
# B/T is the galaxy's own model's.
BULGE_SHARE_MEASURED = 4
# The position angle or the inclination is from the hash.
TILT_GUESSED = 8
INCLINATION_FROM_AXIS_RATIO = 16
TYPE_UNKNOWN = 32
# n and Re / h are both the galaxy's own model's.
BULGE_SHAPE_MEASURED = 64

# A client loads the shapes of a node where the half-light diameter of one of
# its galaxies spans SPRITE_FROM_PX pixels of REFERENCE_PIXEL_RAD (60° over
# 1,080 px), and scales that by its own pixel.
REFERENCE_PIXEL_RAD = np.pi / 3 / 1080
SPRITE_FROM_PX = 1.0

# The side file's columns. The radius is in kpc, comoving. The bulge's n and
# Re / h are bytes of LOG_STEPS per factor of 2, from 2^-INDEX_LOW and
# 2^-RATIO_LOW.
COLUMNS = (
    ("radius", "float16"),
    ("normal_u", "int16"),
    ("normal_v", "int16"),
    ("thickness", "uint8"),
    ("bulge", "uint8"),
    ("bulge_index", "uint8"),
    ("bulge_ratio", "uint8"),
    ("type", "uint8"),
    ("flags", "uint8"),
)
LOG_STEPS = 32
INDEX_LOW = 3
RATIO_LOW = 6
ARRAYS = {name: np.dtype(kind) for name, kind in COLUMNS} | {"reach": np.float32}


def _mix(ids: np.ndarray) -> np.ndarray:
    """SplitMix64 of each ID: 64 even bits."""
    z = ids.astype(np.uint64) + np.uint64(0x9E3779B97F4A7C15)
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))


def _unit(bits: np.ndarray, shift: int) -> np.ndarray:
    """24 bits of a hash as a number in [0, 1)."""
    return ((bits >> np.uint64(shift)) & np.uint64(0xFFFFFF)).astype(float) / 2**24


def sky_axes(ra: np.ndarray, dec: np.ndarray) -> tuple[np.ndarray, ...]:
    """The line of sight from the barycentre, north and east, (n, 3) each."""
    sight = cosmology.unit_vectors(ra, dec)
    north = np.array([0.0, 0.0, 1.0]) - sight[:, 2:3] * sight
    norm = np.linalg.norm(north, axis=1, keepdims=True)
    # At a pole north is any direction across the sight.
    north = np.where(norm > 1e-12, north / np.maximum(norm, 1e-300), [1.0, 0.0, 0.0])
    return sight, north, np.cross(north, sight)


def orientation(
    ra: np.ndarray,
    dec: np.ndarray,
    inclination: np.ndarray,
    position_angle: np.ndarray,
    near: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """The disc normal and the major axis (ICRS, (n, 3)) of a disc at
    `inclination` from face-on and `position_angle` east of north (deg). Its
    near side is the side of the minor axis at `near` (+1 or -1) times the
    direction 90° east of the position angle on the sky."""
    sight, north, east = sky_axes(ra, dec)
    pa = np.radians(position_angle)[:, None]
    i = np.radians(inclination)[:, None]
    major = np.cos(pa) * north + np.sin(pa) * east
    minor = -np.sin(pa) * north + np.cos(pa) * east
    # With near = +1 the side of the disc at +minor on the sky is the near side.
    normal = -np.cos(i) * sight - near[:, None] * np.sin(i) * minor
    return normal, major


def octahedral(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit vectors (n, 3) as two int16 of an octahedral map."""
    p = v / np.abs(v).sum(axis=1, keepdims=True)
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    fold_x = (1 - np.abs(y)) * np.where(x >= 0, 1, -1)
    fold_y = (1 - np.abs(x)) * np.where(y >= 0, 1, -1)
    u = np.where(z < 0, fold_x, x)
    w = np.where(z < 0, fold_y, y)

    def snorm(a: np.ndarray) -> np.ndarray:
        return np.round(np.clip(a, -1, 1) * 32767).astype(np.int16)

    return snorm(u), snorm(w)


def from_octahedral(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """The unit vectors of `octahedral`."""
    x = np.maximum(u.astype(float) / 32767, -1)
    y = np.maximum(v.astype(float) / 32767, -1)
    z = 1 - np.abs(x) - np.abs(y)
    t = np.maximum(-z, 0)
    x = x + np.where(x >= 0, -t, t)
    y = y + np.where(y >= 0, -t, t)
    n = np.stack([x, y, z], axis=1)
    return n / np.linalg.norm(n, axis=1, keepdims=True)


def _drawn(
    codes: np.ndarray,
    relation: dict[str, tuple[float, float, float]],
    untyped: tuple[float, float, float],
    deviate: np.ndarray,
) -> np.ndarray:
    """A split normal draw of each row's relation at its normal `deviate`."""
    table = np.array([untyped, *(relation.get(t, untyped) for t in BROAD_TYPES)])
    median, low, high = table[codes].T
    return median + deviate * np.where(deviate < 0, median - low, high - median)


def _deviate(bits: np.ndarray, shift: int, width: int) -> np.ndarray:
    """The normal deviate of `width` bits of a hash from bit `shift`."""
    count = 1 << width
    table = np.array([NormalDist().inv_cdf((k + 0.5) / count) for k in range(count)])
    return table[((bits >> np.uint64(shift)) & np.uint64(count - 1)).astype(int)]


def log_byte(values: np.ndarray, low: int) -> np.ndarray:
    """Positive values as bytes of LOG_STEPS per factor of 2 from 2^-low."""
    return np.round(np.clip((np.log2(values) + low) * LOG_STEPS, 0, 255))


def from_log_byte(values: np.ndarray | float, low: int) -> np.ndarray:
    """The values of `log_byte`."""
    return 2.0 ** (np.asarray(values) / LOG_STEPS - low)


def _clipped(values: np.ndarray, low: int) -> np.ndarray:
    """Whether `log_byte` holds an end for each value."""
    return (values < from_log_byte(-0.5, low)) | (values > from_log_byte(255.5, low))


def fitted_index(index: np.ndarray | float) -> np.ndarray | bool:
    """Whether each Sérsic n of Salo et al. 2015 is inside FITTED_INDEX."""
    return (index > FITTED_INDEX[0]) & (index < FITTED_INDEX[1])


def _typed(codes: np.ndarray, relation: dict[str, float], untyped: float) -> np.ndarray:
    return np.array([untyped, *(relation.get(t, untyped) for t in BROAD_TYPES)])[codes]


def broad_types(types: pa.Array | pa.ChunkedArray) -> np.ndarray:
    """The broad type code of each morphological type, 0 for none."""
    codes = {t: k + 1.0 for k, t in enumerate(BROAD_TYPES)}
    return brightness.by_type(types, codes, 0).astype(np.uint8)


def shape_rows(
    table: pa.Table, radius_mpc: np.ndarray, z: np.ndarray
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """The side-file columns of Redshift rows (`id`, `ra`, `dec`, `axis_ratio`,
    `position_angle`, `inclination`, `morphological_type` and the bulge
    group), and `reach`: the distance (Mpc) at which the half-light diameter
    spans SPRITE_FROM_PX reference pixels, 0 with no shape. `radius_mpc` is
    the proper half-light radius; a row serves it comoving (times 1 + z), so
    that it spans its catalogue angle from the Sun. Then the rows to count,
    by what they take of the bulge group."""
    ids = table["id"].to_numpy()
    bits = _mix(ids)
    code = broad_types(table["morphological_type"])
    elliptical = code == BROAD_TYPES.index("E") + 1
    log_h = _drawn(
        code,
        {t: tuple(np.log(v)) for t, v in H_PER_Z0.items()},
        tuple(np.log(H_PER_Z0_UNTYPED)),
        _deviate(bits, 48, 8),
    )
    # h_z = z0 / 2: the exponential height of a sech² disc far from its plane.
    thickness = 0.5 / np.exp(log_h)
    share = floats(table, "bulge_share")
    quality = floats(table, "bulge_fit_quality")
    # A row whose B/T is Salo's.
    own = (quality >= MEASURED_QUALITY) & np.isfinite(share)
    own &= ~elliptical | (share >= 1)
    # A model that is all bulge.
    alone = own & (share >= 1)
    drawn = _drawn(code, BULGE_SHARE, BULGE_SHARE_UNTYPED, _deviate(bits, 56, 7))
    bulge = np.clip(np.where(elliptical, 1.0, np.where(own, share, drawn)), 0, 1)
    fit_index = floats(table, "bulge_sersic_index")
    own_index = own & fitted_index(fit_index)
    index = np.where(
        own_index, fit_index, _typed(code, BULGE_INDEX, BULGE_INDEX_UNTYPED)
    )
    fit_ratio = floats(table, "bulge_radius_ratio")
    # Re / h of a converged Sérsic fit with a radius.
    sized = own_index & (fit_ratio > 0)
    own_ratio = sized & (quality >= RATIO_QUALITY)
    size = np.where(
        own_ratio,
        fit_ratio,
        np.where(
            alone,
            EXPONENTIAL_HALF_LIGHT,
            _typed(code, BULGE_RATIO, BULGE_RATIO_UNTYPED),
        ),
    )
    own_ratio |= alone
    counted = {
        "bulge share of salo-2015": own,
        "bulge n of salo-2015": own_index,
        "bulge Re/h of salo-2015": own_ratio,
        "bulge n at a fit limit": own & np.isfinite(fit_index) & ~own_index,
        "bulge Re/h of radius 0": own & (fit_ratio == 0),
        "bulge Re/h of quality 4": sized & (quality < RATIO_QUALITY),
        "bulge n clipped": _clipped(index, INDEX_LOW),
        "bulge Re/h clipped": _clipped(size, RATIO_LOW),
    }
    ratio = floats(table, "axis_ratio")
    angle = floats(table, "position_angle")
    given = floats(table, "inclination")
    cos2 = (ratio**2 - thickness**2) / (1 - thickness**2)
    from_ratio = np.degrees(np.arccos(np.sqrt(np.clip(cos2, 0, 1))))
    tilted = np.isfinite(given) | np.isfinite(ratio)
    guessed = ~np.isfinite(angle) | ~tilted
    # Even over the sphere: cos i even in [0, 1).
    from_hash = np.degrees(np.arccos(_unit(bits, 0)))
    inclination = np.where(
        np.isfinite(given), given, np.where(np.isfinite(ratio), from_ratio, from_hash)
    )
    angle = np.where(np.isfinite(angle), angle, 180 * _unit(bits, 24))
    near = np.where((bits >> np.uint64(63)) == 1, 1.0, -1.0)
    ra, dec = floats(table, "ra"), floats(table, "dec")
    normal, major = orientation(ra, dec, inclination, angle, near)
    normal_u, normal_v = octahedral(np.where(elliptical[:, None], major, normal))

    flags = np.where(guessed, TILT_GUESSED, 0)
    flags |= np.where(
        ~np.isfinite(given) & np.isfinite(ratio), INCLINATION_FROM_AXIS_RATIO, 0
    )
    flags |= np.where(code == 0, TYPE_UNKNOWN, 0)
    flags |= np.where(own, BULGE_SHARE_MEASURED, 0)
    flags |= np.where(own_index & own_ratio, BULGE_SHAPE_MEASURED, 0)
    # An elliptical's thickness byte is its axis ratio on the sky.
    flat = np.where(elliptical, np.where(np.isfinite(ratio), ratio, 1.0), thickness)
    radius = radius_mpc * (1 + z)
    shape = np.isfinite(radius) & (radius > 0)
    reach = 2 * radius / (SPRITE_FROM_PX * REFERENCE_PIXEL_RAD)
    rows = {
        "radius": np.where(shape, radius * 1e3, np.nan).astype(np.float16),
        "normal_u": np.where(shape, normal_u, 0).astype(np.int16),
        "normal_v": np.where(shape, normal_v, 0).astype(np.int16),
        "thickness": np.where(shape, np.round(np.clip(flat, 0, 1) * 255), 0).astype(
            np.uint8
        ),
        "bulge": np.where(shape, np.round(bulge * 255), 0).astype(np.uint8),
        "bulge_index": np.where(shape, log_byte(index, INDEX_LOW), 0).astype(np.uint8),
        "bulge_ratio": np.where(shape, log_byte(size, RATIO_LOW), 0).astype(np.uint8),
        "type": np.where(shape, code, 0).astype(np.uint8),
        "flags": np.where(shape, flags, 0).astype(np.uint8),
        "reach": np.where(shape, reach, 0).astype(np.float32),
    }
    return rows, {name: shape & mask for name, mask in counted.items()}


def empty_rows(n: int) -> dict[str, np.ndarray]:
    """Side-file columns of `n` rows with no shape: star clusters."""
    rows = {name: np.zeros(n, kind) for name, kind in ARRAYS.items()}
    rows["radius"][:] = np.nan
    return rows
