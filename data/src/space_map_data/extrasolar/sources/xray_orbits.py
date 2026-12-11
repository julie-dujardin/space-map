"""The rules that the orbit of an X-ray binary and the disk of its black hole
share, on an X-ray binary row (`sources.xray_binaries`): the donor's mass,
the inclination and the node."""

from collections.abc import Mapping

from space_map_data.constants.stars.disk_axes import Kind

LOW_MASS, HIGH_MASS = "low-mass", "high-mass"
# M☉ per hour of period, and the most that a low-mass donor has.
MAIN_SEQUENCE_DONOR = 0.11
LOW_MASS_DONOR = 1.0
HOURS_PER_DAY = 24.0
# The median inclination of orbits with no preferred direction.
ISOTROPIC_MEDIAN = 60.0
# Position angle (deg) of the node of a disk that no paper orients: its long
# axis lies east-west on the sky, as the client draws it.
DISK_NODE_CONVENTION = 90.0


def disk_node(row: Mapping) -> tuple[float, bool]:
    """The disk's ascending node and whether it relies on a convention or jet."""
    axis = row["disk_axis"]
    if axis is None:
        return DISK_NODE_CONVENTION, True
    return (axis - 90) % 360, row.get("disk_axis_kind") != Kind.ORBIT


def donor_mass(row: Mapping) -> tuple[float | None, bool]:
    """The donor's mass (M☉) of an X-ray binary row, and whether it is
    assumed. A low-mass donor with no mass is the main-sequence star that
    fills its lobe at the period, M = MAIN_SEQUENCE_DONOR per hour (Frank,
    King & Raine 2002, Accretion Power in Astrophysics, eq. 4.11), at most
    LOW_MASS_DONOR. A high-mass donor with no mass has none."""
    mass, period = row["donor_mass"], row["orbital_period"]
    if mass is not None and mass > 0:
        return mass, bool(row["donor_mass_assumed"])
    if row["kind"] != LOW_MASS or not period or period <= 0:
        return None, True
    return min(MAIN_SEQUENCE_DONOR * period * HOURS_PER_DAY, LOW_MASS_DONOR), True


def orbit_inclination(row: Mapping) -> tuple[float, bool]:
    """The orbital inclination (deg) of an X-ray binary row, and whether it
    is assumed: its value, else the middle of its range, else
    ISOTROPIC_MEDIAN held inside a limit."""
    # An ingest row leaves out the columns of a binary with no inclination.
    found, lower, upper = (
        row.get(f"inclination{end}") for end in ("", "_lower", "_upper")
    )
    if found is None and lower is not None and upper is not None:
        found = (lower + upper) / 2
    if found is not None:
        return found, False
    return min(
        max(ISOTROPIC_MEDIAN, lower or 0.0), 90.0 if upper is None else upper
    ), True
