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
    # Ground size of its pixels, for a flight whose pictures show the walls.
    walls_m: float = 0


@dataclass(frozen=True)
class Tower:
    """A mapped building that is a frame of steel beams."""

    # Its name or its id in Overture.
    building: str
    # The width of its top over that of its foot.
    taper: float = 1
    # Metres of the mast on its top.
    mast: float = 0


@dataclass(frozen=True)
class Ramp:
    """A way up to a deck, from the side of its bounds that it starts on."""

    # Where it climbs to, in degrees from north to east.
    heading: float
    # Metres from that side to its foot, and from its foot to the deck.
    start: float
    length: float


@dataclass(frozen=True)
class Deck:
    """A mapped apron that is a hill of concrete."""

    name: str
    # Metres over the sea, of its top and of the foot of its ramps.
    top: float
    foot: float
    ramps: tuple[Ramp, ...]


@dataclass(frozen=True)
class Model:
    """A model of NASA's 3D Resources, placed by hand."""

    # Below their "3D Models".
    file: str
    lon: float
    lat: float
    # Metres over the sea.
    height: float
    # Where its x axis points, in degrees from north to east.
    heading: float
    # Metres for one of its units.
    scale: float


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
    # The lean of the trees in the photo: from how many km east of the west edge
    # of the area, and metres east for each metre of height.
    crowns: tuple[tuple[float, float], ...] = ()
    towers: tuple[Tower, ...] = ()
    decks: tuple[Deck, ...] = ()
    # Metres to the top of its water towers: the map has the foot of the tank.
    water_tower_m: float = 0
    models: tuple[Model, ...] = ()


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
            walls_m=0.3,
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
            walls_m=0.3,
        ),
        Flight(
            2017,
            leans=((0.57, 0.0833),),
            own=((VAB, (0.706, 0)),),
            shadow=(0.99, 1.01),
            dark=0.54,
            cost=0.7,
            walls_m=1.0,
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
    crowns=((0, 0.6), (0.891, -0.5)),
    towers=(
        Tower("LC-39A Fixed Service Structure (FSS)"),
        Tower("LC-39A Integration Tower 1"),
        Tower("SLC-37A Launch Tower"),
        # The lightning towers of LC-39B, which have no name.
        *(
            Tower(building, taper=0.12, mast=36.6)
            for building in (
                "8380206f-e191-4b30-9d4c-a59dfc544e4f",
                "d6ca9ebf-7367-4a82-88c8-03d4f31cc5ae",
                "ec1d3c52-2eb0-4682-a86d-db17a4cde72d",
            )
        ),
    ),
    decks=tuple(
        # The way of the crawler from the south, and a road from the north-west.
        Deck(name, 17, 2, (Ramp(0, 0, 210), Ramp(135, 10, 110)))
        for name in ("LC39A Hardstand", "LC39B Hardstand")
    ),
    water_tower_m=88,
    models=(
        Model(
            "Mobile Launcher/Mobile Launcher (assembled).glb",
            lon=-80.620869,
            lat=28.627306,
            height=17,
            heading=0,
            scale=48.8,
        ),
    ),
)
