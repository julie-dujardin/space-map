"""The sites with surveyed structures, and what was measured for each one."""

from dataclasses import dataclass

from ..grid import Box

_FLORIDA = "America/New_York"


@dataclass(frozen=True)
class Seams:
    """The outlines of the parts of a mosaic, a layer of a service of the
    USDA."""

    service: str
    # The zone of its times. The years do not agree and do not say.
    clock: str
    layer: int = 0


@dataclass(frozen=True)
class Flight:
    """The photo of a year."""

    year: int
    seams: Seams
    # How high it flew, and how far east of the middle of its strips what
    # stands up does not lean. The edges of the lidar's roofs gave both, over
    # 9 km from east to west: a narrow area cannot tell them.
    height_km: float
    off_km: float = 0
    # Whether each part of its mosaic is one exposure, not lines of a scanner.
    exposures: bool = False
    # What it costs to fill from it where another flight sees the ground too.
    cost: float = 0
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
    # The ground with lidar: blocks of the photo, or None for all of them.
    area: tuple[Box, ...] | None
    # The ground whose outlines are needed, ``area`` within it: whole blocks.
    mapped: Box
    # That of the photo first.
    flights: tuple[Flight, ...]
    towers: tuple[Tower, ...] = ()
    decks: tuple[Deck, ...] = ()
    # Metres to the top of its water towers: the map has the foot of the tank.
    water_tower_m: float = 0
    models: tuple[Model, ...] = ()


CAPE_CANAVERAL = Structures(
    lidar="FL_Peninsular_FDEM_Brevard_2018",
    area=(Box.of_tiles(14, 9042, 5589, 9043, 5590),),
    # The launch pads too.
    mapped=Box.of_tiles(14, 9038, 5585, 9052, 5597),
    flights=(
        Flight(
            2025,
            Seams("2025_Florida_Image_Dates", _FLORIDA),
            height_km=9.7,
            off_km=0.3,
            exposures=True,
            walls_m=0.3,
        ),
        Flight(
            2022,
            Seams("Seamlines_FL12_2021", _FLORIDA),
            height_km=5.6,
            off_km=0.3,
            cost=0.3,
        ),
        Flight(
            2023,
            Seams("2023_Florida_Image_Dates", _FLORIDA),
            height_km=4.4,
            cost=0.35,
            walls_m=0.3,
        ),
        Flight(
            2017,
            Seams("FL2017_Seamlines", "UTC"),
            height_km=7.9,
            off_km=-0.2,
            cost=0.7,
            walls_m=1.0,
        ),
        Flight(
            2013,
            Seams("NAIP_Image_Date_Seamlines_2013", _FLORIDA, layer=6),
            height_km=5.0,
            off_km=-0.3,
            cost=0.8,
        ),
    ),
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
