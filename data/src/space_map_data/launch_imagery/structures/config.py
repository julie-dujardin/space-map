"""The sites with surveyed structures, and what was measured for each one."""

from dataclasses import dataclass, replace

from ..grid import Box

_FLORIDA, _TEXAS = "America/New_York", "America/Chicago"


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
    # None where nobody publishes them: the pictures then say how things lean.
    seams: Seams | None = None
    # The day of one without seams, as good as it is known.
    day: str = ""
    # How high it flew, and how far east of the middle of its strips what
    # stands up does not lean. The edges of the lidar's roofs gave both, over
    # 9 km from east to west: a narrow area cannot tell them.
    height_km: float = 0
    off_km: float = 0
    # Whether each part of its mosaic is one exposure, not lines of a scanner.
    exposures: bool = False
    # What it costs to fill from it where another flight sees the ground too.
    cost: float = 0
    # Ground size of its pixels, for a flight whose pictures show the walls.
    walls_m: float = 0
    # Without seams: buildings by their id or name, with the metres east and north
    # that the top lies from the foot for a metre of height. For those that the
    # pictures do not tell: the beams of a tower are too thin, and a seam can be
    # between neighbours.
    leans: tuple[tuple[str, float, float], ...] = ()

    def __post_init__(self) -> None:
        said = bool(self.seams), bool(self.height_km), not self.day
        if len(set(said)) > 1:
            raise ValueError(f"{self.year} needs seams and a height, or a day")


@dataclass(frozen=True)
class Tower:
    """A frame of steel beams."""

    # Its name or its id in Overture.
    building: str
    # Metres to its top, where the map has none or a wrong one.
    height: float = 0
    # The longitude and the latitude of its foot and the metres across, where
    # the map lacks it.
    foot: tuple[float, float, float] | None = None
    # The width of its top over that of its foot.
    taper: float = 1
    # Metres of the mast on its top.
    mast: float = 0
    # The first year that it stood in.
    since: int = 0

    def has(self, row: dict) -> bool:
        """Whether it is a building of the outlines."""
        return self.building in (row["id"], (row["names"] or {}).get("primary"))


@dataclass(frozen=True)
class WaterTower:
    """A mapped tank on legs."""

    # Its id in Overture.
    work: str
    # Metres to its top: the map has the foot of the tank, or nothing.
    height: float
    # The first year that it stood in.
    since: int = 0

    def has(self, row: dict) -> bool:
        """Whether it is a building of the outlines."""
        return self.work == row["id"]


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
    water_towers: tuple[WaterTower, ...] = ()
    # The ids of what is mapped as a building and is none, though the photo shows
    # its edges: launch tables, ledges, slabs, yards.
    bare: tuple[str, ...] = ()
    models: tuple[Model, ...] = ()
    # The point cloud for the ground that ``lidar`` lacks.
    older_lidar: str | None = None
    # Metres of buildings in the photo, by id, where the map has another height.
    heights: tuple[tuple[str, float], ...] = ()
    # Whether much was built in the place of what the lidar has.
    rebuilt: bool = False


CAPE_CANAVERAL = Structures(
    lidar="FL_Peninsular_FDEM_Brevard_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 9035, 5582, 9056, 5607),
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
        Tower("LC-39A Integration Tower 1", since=2023),
        Tower("SLC-37A Launch Tower"),
        # The crew tower of SLC-40, and one of the two towers of SLC-36. Heights
        # from the obstacle file of the FAA: 12-230859, 12-166501, 12-166502.
        Tower("e56189eb-a716-4f86-94e1-a77681cfee2d", height=80.8, since=2024),
        Tower("a0d53523-9b47-4514-8446-fd1bb399dcf6", height=175, since=2018),
        Tower(
            "SLC-36 lightning tower",
            height=175,
            foot=(-80.537925, 28.47152, 14),
            taper=0.12,
            since=2018,
        ),
        # Where and as high as the lidar has them, and their shadows in the photo.
        Tower(
            "SLC-41 crew tower",
            height=62,
            foot=(-80.583025, 28.583595, 17),
            since=2015,
        ),
        *(
            Tower(f"{pad} lightning tower {number}", 105, (*place, 12), taper=0.2)
            for pad, places in (
                (
                    "SLC-41",
                    (
                        (-80.583185, 28.583996),
                        (-80.582378, 28.583880),
                        (-80.583398, 28.582944),
                        (-80.582582, 28.582812),
                    ),
                ),
                (
                    "SLC-40",
                    (
                        (-80.577507, 28.562528),
                        (-80.576702, 28.562412),
                        (-80.577727, 28.561430),
                        (-80.576912, 28.561299),
                    ),
                ),
            )
            for number, place in enumerate(places, 1)
        ),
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
    water_towers=(
        # Those of LC-39A and LC-39B.
        WaterTower("323652ea-e05f-39c7-a6fc-43a2c0ffe1f0", 88),
        WaterTower("c2d118c0-58a4-3af6-b8d0-2b5c78bc31bc", 88),
        # From the obstacle file of the FAA, 12-163755 (SLC-36) and 12-000400.
        WaterTower("39b71fa2-b2fe-3c01-b6eb-0fd420242d26", 105.2, since=2018),
        WaterTower("ccec3780-2773-3f84-9c7d-2346415d96a6", 48.8),
    ),
    bare=(
        # The launch table and a deck of SLC-41, and two edges of the pad of
        # LC-39B.
        "2d621529-8112-4e26-aee3-05da5eb367b9",
        "62b9fc21-191d-43c2-bd91-3b51d72ca7ed",
        "a4f84067-a874-4214-82cb-f9abf495dafe",
        "4f21b8d6-dfda-414a-b3d6-6665004cf591",
        # At LC-15 and LC-16: the flame deflector, the ramp, and a round slab.
        "07bc4830-96f0-4ab1-84ed-2172d94ef43e",
        "e7ac77f9-8d29-4183-a1af-506abecc64ba",
        "7590a9df-4002-4c4b-9111-3e85d36b360e",
        # Grass between parked cars, parked cars, and yards with tents and a shed.
        "c5bdd855-4197-47f3-ba30-6b0e7b1bd65b",
        "8abc0cd1-3780-47b0-bd6c-f5ad2e8acd63",
        "9564bcc3-bafd-4111-adc7-cda5ebbb225a",
        "ad55fa68-ebb8-40e5-9f4e-651c648bfa6c",
    ),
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

_RIO_GRANDE = "TX_LowerRioGrande_2_D22"
_SOUTH_TEXAS = "USGS_LPC_TX_South_B8_2018_LAS_2019"
_TEXAS_2024 = Flight(
    2024,
    Seams("2024_Texas_Image_Dates", _TEXAS),
    height_km=5.8,
    off_km=0.7,
    walls_m=0.6,
)
_TEXAS_2022 = Flight(
    2022,
    Seams("Texas_2022_Image_Dates", _TEXAS, layer=1),
    height_km=8,
    off_km=-1.2,
    cost=0.5,
    walls_m=0.6,
)
# Few buildings of the lidar stood yet: its height is a usual one.
_TEXAS_2020 = Flight(2020, Seams("Seamlines_tx48_2020", _TEXAS), height_km=6, cost=0.7)

STARBASE = Structures(
    lidar=_RIO_GRANDE,
    older_lidar=_SOUTH_TEXAS,
    area=None,
    mapped=Box.of_tiles(14, 7534, 5822, 7543, 5829),
    flights=(
        # Nobody says the day: the sun stood so high on it.
        Flight(
            2026,
            day="2026-01-14",
            walls_m=0.3,
            leans=(
                ("Starbase Integration Tower 1", -0.085, 0.45),
                ("Starbase Integration Tower 2", -0.27, 0.51),
                # A seam of the photo is between it and Mega Bay 2.
                ("Mega Bay", -0.15, 0.10),
                # Two rockets that the map has 4 m too far west.
                ("B12", 0.07, 0.12),
                ("S20", 0.07, 0.14),
                # The apartments by the river, that nothing has the height of: from
                # the corners of their neighbours and those of their shadows.
                *(
                    (building, -0.1, -0.6)
                    for building in (
                        "1835342d-4368-4b61-8446-58d681cb7c8d",
                        "8853e230-b1ea-4e14-b8d6-5aae0c3f7968",
                        "e57025a7-0b4a-46c9-975e-ea242a69b877",
                    )
                ),
            ),
        ),
        replace(_TEXAS_2024, cost=0.3),
        _TEXAS_2022,
        _TEXAS_2020,
    ),
    towers=(
        # The height of the lidar.
        Tower("Starbase Integration Tower 1", height=149, since=2021),
        Tower("Starbase Integration Tower 2", since=2024),
    ),
    bare=(
        # The flame trench of Pad 1, which the map has 146 m high.
        "3f196048-ef79-4ff0-a266-de1c5259a3e7",
        # Apartments by the river, that the map has 12 m too far north-west.
        "26431d37-0971-4d74-93ed-cb5846dfb20f",
    ),
    heights=(
        # Gigabay: the decks of its frame of steel, which is to be 116 m high.
        ("98cd8a79-81b2-4b7c-961e-178b5794792c", 20),
    ),
    rebuilt=True,
)

MASSEYS = Structures(
    lidar=_RIO_GRANDE,
    older_lidar=_SOUTH_TEXAS,
    area=None,
    mapped=Box.of_tiles(14, 7529, 5827, 7534, 5832),
    flights=(_TEXAS_2024, _TEXAS_2022, _TEXAS_2020),
    towers=(
        # Open frames, as high as their shadows of 2024 are long.
        Tower("Crush Test Stand", height=28, since=2023),
        Tower("Nosecone Testing Cage", height=20, since=2023),
    ),
)
