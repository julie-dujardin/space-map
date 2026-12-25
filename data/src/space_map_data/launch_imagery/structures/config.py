"""The sites with surveyed structures, and what was measured for each one."""

from dataclasses import dataclass

from ..grid import Box

VAB = "Vehicle Assembly Building"


@dataclass(frozen=True)
class Flight:
    """How the flight of a year sees what stands up. All of it was measured
    once: the leans on the edges of the lidar's roofs, and the shadows on
    that of the tallest building."""

    year: int
    # Metres east that a roof lies for each metre of its height, at the west
    # edge of the area, and what each km to the east adds. A mosaic has a pair
    # for each of its frames, from west to east.
    leans: tuple[tuple[float, float], ...]
    # The lean of buildings measured on their own, by their name: metres east
    # and north.
    own: tuple[tuple[str, tuple[float, float]], ...]
    # Metres east and north of a shadow for each metre of height, and how much
    # darker it is, as a log of light.
    shadow: tuple[float, float]
    dark: float
    # What it costs to fill from it where another flight sees the ground too.
    cost: float = 0
    # Where two frames meet, for the buildings that do not tell their own.
    meet_km: float = 0


@dataclass(frozen=True)
class Structures:
    # The name of the point cloud in the USGS's public bucket.
    lidar: str
    # The ground with lidar: whole tiles of the finest level of the photo.
    area: Box
    # The ground whose outlines are needed, ``area`` within it: whole tiles.
    mapped: Box
    # That of the photo first.
    flights: tuple[Flight, ...]
    # Files of NASA's 3D Resources, below their "3D Models".
    models: tuple[str, ...]


CAPE_CANAVERAL = Structures(
    lidar="FL_Peninsular_FDEM_Brevard_2018",
    area=Box.of_tiles(16, 36168, 22358, 36173, 22363),
    # The launch pads too.
    mapped=Box.of_tiles(14, 9038, 5585, 9052, 5597),
    flights=(
        Flight(
            2025,
            leans=((0.5, 0), (-0.55, 0)),
            own=((VAB, (-0.534, -0.013)),),
            shadow=(-1.28, -0.04),
            dark=0.39,
            meet_km=1,
        ),
        Flight(
            2022,
            leans=((0.01, 0.0333),),
            own=((VAB, (-0.008, 0)),),
            shadow=(-0.51, 1.23),
            dark=1.13,
            cost=0.3,
        ),
        Flight(
            2023,
            leans=((-0.54, 0.1667),),
            own=((VAB, (-0.37, 0)),),
            shadow=(0.40, 1.25),
            dark=0.69,
            cost=0.35,
        ),
        Flight(
            2017,
            leans=((0.57, 0.0833),),
            own=((VAB, (0.706, 0)),),
            shadow=(0.99, 1.01),
            dark=0.54,
            cost=0.7,
        ),
        Flight(
            2013,
            leans=((-0.14, 0.15),),
            own=((VAB, (-0.046, 0)),),
            shadow=(-1.27, -0.19),
            dark=0.78,
            cost=0.8,
        ),
    ),
    models=("Mobile Launcher/Mobile Launcher (assembled).glb",),
)
