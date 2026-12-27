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
    # The same: places in degrees, with the metres east and north that a shadow
    # falls there for a metre of height, where too few heights are known for the
    # pictures to say it. The nearest one counts.
    shadows: tuple[tuple[float, float, float, float], ...] = ()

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
    # The name of the point cloud in the USGS's public bucket. Without one, the
    # trees are as high as `canopy` has them, and the buildings as the map, their
    # shadows or their size say.
    lidar: str | None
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
    # Whether the map of the GSI has buildings that Overture lacks.
    gsi: bool = False
    # Buildings by id that are drawn as their mapped parts.
    parts: tuple[str, ...] = ()
    # Metres of buildings and parts, by id, that were read by eye in the photo:
    # from their shadows, how far their roofs lean, or their storeys.
    by_eye: tuple[tuple[str, float], ...] = ()
    # Metres east and north that the trees of `canopy` lie from those of the
    # photo.
    canopy_off: tuple[float, float] | None = None

    @property
    def given(self) -> dict[str, float]:
        """The metres of ``heights`` and ``by_eye``."""
        return dict((*self.heights, *self.by_eye))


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

# The VAB of Tanegashima, and its parts whose roofs show their lean.
_VAB = "6dfef5c8-c703-424c-b38c-c0a507a10894"
_VAB_PARTS = (
    "fe27d863-ee21-3db0-b28d-f5945ca9dc86",
    "fc492a94-03cf-31ef-a51e-22cf82a14d7e",
    "ff5458c6-e1ef-365d-8b95-98831f4bc6ee",
    "1b77663e-bc25-380e-96f9-7e1ec6beb3b8",
)

TANEGASHIMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28300, 5421, 28308, 5429),
    flights=(
        # Nobody says the day: the sun stood so on it for the VAB and the towers
        # of the pads, whose heights are known.
        Flight(
            2025,
            day="2025-10-10",
            leans=(
                *((part, 0.265, -0.105) for part in _VAB_PARTS),
                ("Weather mast", 0.17, 0),
                ("Pad 2 lightning tower 1", 0.36, 0.03),
                ("Pad 2 lightning tower 2", 0.36, 0.03),
                ("Pad 1 lightning tower 1", -0.29, -0.09),
                ("Pad 1 lightning tower 2", -0.26, 0.02),
            ),
            shadows=(
                (130.956, 30.395, -0.5, 0.77),
                (130.972, 30.403, -0.62, 0.77),
                (130.9753, 30.401, -0.51, 0.75),
                (130.9773, 30.401, -0.38, 0.75),
            ),
        ),
        Flight(
            2018,
            day="2018-08-01",
            cost=0.4,
            leans=(
                *((part, 0.105, 0.167) for part in _VAB_PARTS),
                ("Pad 2 lightning tower 1", 0.2, 0.04),
                ("Pad 2 lightning tower 2", 0.25, 0.05),
                ("Pad 1 lightning tower 1", 0.2, 0),
                ("Pad 1 lightning tower 2", 0.29, 0.08),
            ),
            shadows=((130.972, 30.403, -0.46, 0.16),),
        ),
    ),
    towers=(
        # Heights from JAXA's press kit of H-IIB F1.
        Tower("Weather mast", 80, (130.9679276, 30.4001711, 14), taper=0.1),
        *(
            Tower(f"Pad {pad} lightning tower {number}", 75.5, (*foot, 15), taper=0.1)
            for pad, number, foot in (
                (2, 1, (130.975531, 30.401156)),
                (2, 2, (130.975302, 30.400851)),
                (1, 1, (130.977495, 30.401217)),
                (1, 2, (130.977344, 30.400889)),
            )
        ),
    ),
    bare=(
        # Two fields, a house that was pulled down, and what stood on the two pads.
        "9888fda1-dfd5-4f24-ae83-f875db429f6b",
        "0d30dd04-1900-403e-869f-2289f9efe57a",
        "688b83a1-7294-4d21-97cf-a394f5c45eb3",
        "af2630e4-3b40-4f1c-887c-b4e5ee322037",
        "b6def341-1c64-47dc-a753-82db28c9c567",
    ),
    gsi=True,
    parts=(_VAB,),
    by_eye=(
        # The parts of the VAB: three by how far their roofs lean.
        ("fc492a94-03cf-31ef-a51e-22cf82a14d7e", 75),
        ("1b77663e-bc25-380e-96f9-7e1ec6beb3b8", 22),
        ("ff5458c6-e1ef-365d-8b95-98831f4bc6ee", 68),
        ("52f78a41-106d-31e3-aaca-294a2897bb1c", 15),
        # Those of the space center.
        ("54678cca-e9ce-4480-b6a4-680e8a16e237", 15),
        ("648da288-ca71-42a8-aab3-897190af2e3b", 14),
        ("0fe2470b-e0d1-46c7-8971-6c953a3dc6d1", 18),
        ("9b4f97f2-8dd0-4c30-ab9b-79f0bb7dc44b", 22),
        ("7c97b9fa-a265-4b98-b10f-3434d3c7e983", 16),
        ("cee6145e-bdcc-43cd-8efc-bd272c8b52f1", 15),
        ("0c64bb31-43f2-4ed6-9d54-c79043b66f3c", 10),
        ("c5520096-c4cc-495a-8ab2-0bfea51be6ff", 10),
        ("82e3ed80-9f95-48d9-8c68-7b0bd528183d", 9),
        ("9ca4a4c3-30b0-42f3-8a91-7c35b1a84864", 8),
        ("02baa809-2449-4902-8842-b4eb39e0a104", 8),
        ("9f11f805-5804-4583-9b81-3105f4cdd2c7", 8),
        ("2b48e21b-bc4e-47ae-b3e5-9ed00ad16f38", 7),
        ("56863df0-0871-4eab-9914-609e7b3d3c70", 6.5),
        ("c44e260a-24d1-4d70-a11f-23080f70ae0d", 6),
        ("b1e50cfd-ba88-4e0d-ab4c-d1debbaa0f49", 6),
        ("1a30b926-d4fc-49ab-b4e0-28f42215c47a", 5.5),
        ("fad66e8e-77c6-47ad-97af-37d497286762", 5),
        ("bb6807f5-3445-4f0a-a655-8cbad507e47a", 5),
        ("f56181ce-c01f-4a4c-a47b-8a8ece9b94c7", 5),
        ("6b85e308-a0b2-4493-a152-9698f7420f9f", 5),
        ("92f6b683-841c-4aa2-aa06-28667bea31d1", 5),
        ("8de0be88-573b-490c-9937-c88def8776b0", 5),
        ("ec9c54d4-0def-431c-8dfb-c214dfdd1720", 5),
        ("53d4b25b-0cbb-4ece-bf1a-1d0a992c6e9c", 5),
        ("78ba788c-9baa-497e-a936-4aba94ed83f8", 5),
        ("68ef219e-31ea-4370-a81c-16b05f9b233c", 4.5),
        ("9bc4ca98-bc55-4ae5-9038-b491f9d178e0", 4),
        ("6061eb66-e000-4797-872e-3a91df758e63", 4),
        ("b0f0eb88-51ba-47e2-801e-14bc5eec9dea", 4),
        ("05fa1152-0b2e-438e-b32c-38de0973d5ae", 4),
        ("2437287b-9c64-4c60-bf4e-8b21a75a82cb", 4),
        ("8ad83660-9eac-4380-aded-a3550f83e0a8", 4),
        ("dae8b81a-6ee5-4438-bae1-d9adc9152ccb", 3),
        ("d4850c3d-27c1-418b-a417-38c3f656ae48", 3),
        ("8fcc4605-b79b-47fb-a7f0-a021da3b0ba0", 3),
        ("160101f5-d14b-47a3-9915-1712cab62d1a", 3),
        ("72a2ff2c-7d7e-4533-847f-f590d446826f", 3),
        # Three storeys on a hill, which makes their shadow too long.
        ("f7b6dc7a-a2f4-4a73-8dda-c08139ada822", 10),
    ),
)

UCHINOURA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28311, 5344, 28319, 5351),
    flights=(
        # Nobody says the day: the sun stood so on it for the tower of the M-V.
        Flight(
            2020,
            day="2020-11-05",
            leans=(("90a69ab4-0296-4fe3-ba89-dcf48bc046c1", 0.02, 0.1),),
            shadows=((131.081, 31.252, 0.02, 1.1), (131.077, 31.275, 0.19, 1.11)),
        ),
    ),
    bare=(
        # Pulled down before 2020 beside the dish of 34 m, then fields.
        "78d29087-4fec-4d0e-864c-6395bf82b432",
        "2d05ab76-ac53-4171-8925-1319ea856ff4",
        "6668034d-08ae-48c1-9304-d7baa7f8a75f",
        "6e532d8e-d05c-485d-aec2-c40c0e2aa811",
        "4b760730-583d-4884-80db-26726d28794b",
        "edd7848a-72f4-4850-ae51-d474fa3db46e",
        "9b666a9c-474a-47f1-89ab-3577ee96e7ac",
    ),
    heights=(
        # The tower of the M-V, from ISAS's yearly report (NDL pid 10195787).
        ("90a69ab4-0296-4fe3-ba89-dcf48bc046c1", 47),
    ),
    gsi=True,
    by_eye=(
        ("69f12f02-2230-4772-bcce-7bf2c906714e", 18),
        ("7a14fe25-90b9-477f-b4e2-6ba836c0dfb7", 16),
        ("794db311-140a-417e-af23-6d3d5cf9a659", 7.5),
        ("03ee0a17-bdba-459e-a74a-42f5f19564cd", 7),
        ("7dc08257-aa68-4626-b5fe-eec693b6858b", 6),
        ("d1d952cf-bcb5-4c76-892f-023c9a1be497", 6),
        ("66da2cee-ec3b-4cb3-8717-6b020a925ac0", 6),
        ("72888cba-66d2-46ea-a390-75c06d303a5f", 6),
        ("28bf700f-359b-4568-aadd-8ea38641445f", 5),
        ("c54d8b6d-b3ee-42cc-9d17-e1cd4670465e", 5),
        ("cc60f70d-17f6-4c6f-a578-777ea8b418de", 5),
        ("4283f289-be27-43bc-b891-21a11fd2e52c", 5),
        ("8c637758-6342-4c45-93b9-ae87cc651c49", 5),
        ("95a4eeec-b927-4153-90ff-5def5fbf492a", 5),
        ("912f6f71-2ebc-48d3-8a79-d326f243b64a", 5),
        ("ba5e2906-5033-4733-8592-836a8bd3f9e0", 5),
        ("4cf8e34a-b443-4f92-8a8e-da014fb64301", 5),
        ("9770cb03-d3da-44bc-a3aa-60ddcdfb7721", 5),
        ("5edcdd6c-c40e-4bb3-b371-16b0efd10edc", 5),
        ("d67d6993-36f2-4a0b-942f-d22c6f1d12de", 5),
        ("c1829859-2908-43b9-9c9a-ec83ede2d49d", 4),
        ("e83190a2-ac83-4620-bb58-88590852879e", 4),
        ("b37e0079-af32-4cd1-9f03-6c9652c22b23", 4),
        ("f29b357f-9832-44f6-a032-83660e53d52e", 4),
        ("d3deea74-df70-4e13-b3aa-4eafdb910444", 4),
        ("6f364820-3a2a-421d-b0c7-3fb5fb828b46", 4),
        ("2a8833d3-c0a6-49b2-aa3e-2d6a4e786c29", 4),
        ("b49fe7f2-a693-448c-8579-d88e908c11bc", 3.5),
        # Greenhouses.
        ("8a20aaaf-f196-4678-b55d-ce30b025364c", 3),
        ("ea50a85a-edc4-4ff0-b83e-3ddc9c452dc2", 3),
        ("162c1409-5caf-4965-980d-66601d611678", 3),
        ("8c5d101e-f01b-4c49-a759-87341c29d767", 3),
    ),
    # Their rims fit those in the photo best so, on nearly every block alike.
    canopy_off=(-6, -11),
)
