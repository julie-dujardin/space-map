"""The sites with surveyed structures, and what was measured for each one."""

import math
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import NamedTuple

from ..cap import NorthCap
from ..grid import DEGREE_M, Box

_FLORIDA, _TEXAS = "America/New_York", "America/Chicago"
_VIRGINIA, _ARIZONA = "America/New_York", "America/Phoenix"
_CALIFORNIA, _NEW_MEXICO = "America/Los_Angeles", "America/Denver"
_DSN_34M = "Deep Space Network 34-meter/Deep Space Network 34-meter.glb"

# Square metres of a house in a village, and metres that it does not reach. Then
# those that a hut can have, whatever its width.
_HOUSE_M2, _HOUSE_M, _HUT_M = 600, 10, 8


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
    # Whether it is the scene of a satellite, whose day then has the time in UTC. It
    # looks straight down, and is too soft to show how high a building is.
    orbit: bool = False
    # How high it flew, and how far east of the middle of its strips what
    # stands up does not lean. The edges of the lidar's roofs gave both, over
    # 9 km from east to west: a narrow area cannot tell them.
    height_km: float = 0
    off_km: float = 0
    # Whether each part of its mosaic is one exposure, not lines of a scanner.
    exposures: bool = False
    # Whether its strips go east and west. An exposure then is as long as its strip
    # is wide, and what stands leans from its middle to the east too.
    east_west: bool = False
    # What it costs to fill from it where another flight sees the ground too.
    cost: float = 0
    # Ground size of its pixels, for a flight whose pictures show the walls.
    walls_m: float = 0
    # Without seams: buildings by their id or name, with the metres east and north
    # that the top lies from the foot for a metre of height. For those that the
    # pictures do not tell: the beams of a tower are too thin, and a seam can be
    # between neighbours.
    leans: tuple[tuple[str, float, float], ...] = ()
    # The same: the corners in degrees, from south to north, of a seam past which the
    # tops lean another way, where the pictures of one side outvote the other.
    split: tuple[tuple[float, float], ...] = ()
    # Without seams: longitudes from west to east, with the metres east that crowns
    # of trees lie there from their feet for a metre of height, as the green of the
    # picture says. Between two of them it changes evenly. For a wood that leans less
    # than its buildings, as the picture was laid on it, or that has few of them.
    crowns: tuple[tuple[float, float], ...] = ()
    # The same: places in degrees, with the metres east and north that a shadow
    # falls there for a metre of height, where too few heights are known for the
    # pictures to say it. The nearest one counts.
    shadows: tuple[tuple[float, float, float, float], ...] = ()

    def __post_init__(self) -> None:
        said = bool(self.seams), bool(self.height_km), not self.day
        if len(set(said)) > 1:
            raise ValueError(f"{self.year} needs seams and a height, or a day")
        if self.orbit and "T" not in self.day:
            raise ValueError(f"the scene of {self.year} needs its time")


@dataclass(frozen=True)
class Cross:
    """A tower of concrete with four arms, which get shorter at each of its steps."""

    # Where one of its arms points, in degrees from north to east.
    heading: float
    # Metres across its arms.
    arm: float
    # From its foot up: metres from its middle to the ends of the arms, and over its
    # foot to their top.
    steps: tuple[tuple[float, float], ...]
    # Metres across and to the top of the slab with eight sides that it stands on.
    slab: tuple[float, float]


@dataclass(frozen=True)
class Tower:
    """A frame of steel beams, or a ``cross``."""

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
    cross: Cross | None = None

    def has(self, row: dict) -> bool:
        """Whether it is a building of the outlines."""
        return self.building in (row["id"], (row["names"] or {}).get("primary"))


@dataclass(frozen=True)
class SolarTelescope:
    """A square tower, turned to the way of a square tube that comes down from it on
    one of its edges, into the ground."""

    # Its id in Overture.
    building: str
    # The longitude and the latitude of the middle of the tower.
    place: tuple[float, float]
    # Metres across the tower, to its top, and to that of the mirror on its far
    # corner.
    width: float
    height: float
    mirror: float
    # Where the tube goes, in degrees from north to east, and how steep it is.
    heading: float
    slope: float
    # Metres across the tube, from the middle of the tower to the upper end of
    # its highest edge, and up to there.
    tube: float
    start: float
    top: float


@dataclass(frozen=True)
class Cone:
    """A roof or a tower with flat sides that lean in, on upright walls."""

    # Its id in Overture.
    building: str
    # The longitude and the latitude of the middle of its foot.
    place: tuple[float, float]
    sides: int
    # Metres from side to side, where they start to lean and at the top.
    foot: float
    top: float
    # Metres up to both.
    start: float
    height: float
    # Metres east and north from the middle of its foot to that of its top.
    over: tuple[float, float] = (0, 0)
    # Degrees clockwise from north to the way that its first side faces.
    turn: float = 0


@dataclass(frozen=True)
class Radome:
    """More than half of a ball, around a dish or a telescope, on the flat roof of its
    building."""

    # Its id in Overture.
    building: str
    # The longitude and the latitude of its middle.
    place: tuple[float, float]
    # Metres across, to its top and to the roof.
    across: float
    top: float
    roof: float
    # Metres of upright wall between the roof and the ball.
    wall: float = 0


@dataclass(frozen=True)
class WaterTower:
    """A tank on legs."""

    # Its id in Overture, or a name for one that the map lacks.
    work: str
    # Metres to its top: the map has the foot of the tank, or nothing.
    height: float
    # The first year that it stood in.
    since: int = 0
    # The longitude and the latitude of its foot, where the map lacks it.
    place: tuple[float, float] | None = None
    # Metres across of its tank, where that is known.
    tank: float = 0
    # Whether a pillar carries it, and not legs.
    pillar: bool = False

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
class Stood:
    """A round space with a dish in it, or a part of one, in the photo of a year:
    dishes turn, and some move. The photo then shows the ground without it."""

    year: int
    lon: float
    lat: float
    # Metres across, and from the ground to its top.
    across: float
    height: float
    # How much darker its shadow is than the ground around, as a log of light. For one
    # so wide that its edge does not say it of its middle.
    dark: float = 0


@dataclass(frozen=True)
class Model:
    """A 3D model, placed by hand."""

    # Below the "3D Models" of NASA's 3D Resources, or one of `prints.PRINTS`.
    file: str
    lon: float
    lat: float
    # Metres over the sea, or None for the ground that the renderer draws there.
    height: float | None
    # Where its x axis points, in degrees from north to east.
    heading: float
    # Metres for one of its units.
    scale: float
    # The longitude, the latitude and the metres across of the ground on which the
    # photo shows the real thing.
    pictured: tuple[float, float, float] | None = None
    # Degrees that its dish is tipped down from how the file has it. It then faces 90
    # degrees clockwise of ``heading``, but NASA's of 34 m along it.
    tip: float = 0
    # Whether its dish comes without the mount: a building carries it.
    alone: bool = False
    # Metres from the ground to its foot, on something that is drawn under it. For one
    # without a height.
    raised: float = 0


@dataclass(frozen=True)
class Structures:
    # The name of the point cloud in the USGS's public bucket. The height map takes the
    # shape of its ground from it. Without one, the trees are as high as `canopy` has
    # them, and the buildings as the map, their shadows or their size say.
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
    solar_telescopes: tuple[SolarTelescope, ...] = ()
    # Some of one building can stand on each other.
    cones: tuple[Cone, ...] = ()
    radomes: tuple[Radome, ...] = ()
    # The ids of what is mapped as a building and is none, though the photo shows
    # its edges: launch tables, ledges, slabs, yards.
    bare: tuple[str, ...] = ()
    models: tuple[Model, ...] = ()
    stood: tuple[Stood, ...] = ()
    # The point cloud for the ground that ``lidar`` lacks.
    older_lidar: str | None = None
    # The names of the files of ``lidar`` where its host has a captcha: a person saves
    # them.
    saved: tuple[str, ...] = ()
    # Metres of buildings and tanks, by id, where the map has another height or none.
    heights: tuple[tuple[str, float], ...] = ()
    # Metres east and north from where the map has an outline, by id, to where the
    # lidar has the building. Then the metres across of a dome that the map has
    # too small or square, or whose shutters hide its ball from the lidar.
    moved: tuple[tuple[str, float, float] | tuple[str, float, float, float], ...] = ()
    # Domes that the map lacks or has as a part of an outline: a name, the longitude,
    # the latitude and the metres across.
    unmapped_domes: tuple[tuple[str, float, float, float], ...] = ()
    # Buildings that the map lacks: a name, and the corners in degrees.
    unmapped_buildings: tuple[tuple[str, tuple[tuple[float, float], ...]], ...] = ()
    # The corners of buildings, by id, in degrees, where the map has another shape
    # than the lidar.
    traced: tuple[tuple[str, tuple[tuple[float, float], ...]], ...] = ()
    # Those of ``moved`` with a dome, by id, whose outline has other roofs too.
    annexed: tuple[str, ...] = ()
    # The ids of buildings whose roof the lidar has as ground, all of it or a part.
    mistaken: tuple[str, ...] = ()
    # Settlements of low houses under tall trees, whose crowns the lidar has.
    wooded: tuple[Box, ...] = ()
    # Whether the lidar has trees where the photo has huts and new houses: see
    # `most_m`.
    overgrown: bool = False
    # Metres of the tallest tree in the lidar, where they are not the usual 25.
    tree_m: float = 0
    # Whether nothing was built or cleared around its buildings between the flights: a
    # forest looks changed in each of them.
    steady: bool = False
    # Whether much was built in the place of what the lidar has.
    rebuilt: bool = False
    # Whether the map of the GSI has buildings that Overture lacks.
    gsi: bool = False
    # Whether the buildings are those of the BD TOPO, where it has some.
    bdtopo: bool = False
    # Buildings by id that are drawn as their mapped parts, and parts by id that are
    # drawn beside the rest of their building.
    parts: tuple[str, ...] = ()
    # Metres of buildings and parts, by id, that were read by eye in the photo:
    # from their shadows, how far their roofs lean, or their storeys.
    by_eye: tuple[tuple[str, float], ...] = ()
    # Metres east and north that the trees of `canopy` lie from those of the
    # photo.
    canopy_off: tuple[float, float] | None = None
    # The least NDVI of a living tree in the photo, where there was a fire after the
    # lidar, or where the photo is of a wood without leaves.
    alive: float = 0
    # Whether the outlines go to where the lidar has their buildings.
    fitted: bool = False
    # Whether the ground falls enough under the buildings to move their shadows.
    hilly: bool = False
    # Whether a round roof is a dome. Without it, one is as flat as the others, but
    # for those whose metres across are known. In a town, many a hipped roof and
    # tree over a house would pass for one.
    domes: bool = False
    # How far from a place of the site one can be, where its photo has a town too.
    domes_km: float = 0
    # Whether wide buildings have narrow towers, such as the headframe of a mine.
    narrow: bool = False
    # Whether buildings that touch keep the heights of the lidar over each other. On a
    # ridge the ground of the renderer has metres more under one than under the next.
    joined: bool = False

    @property
    def given(self) -> dict[str, float]:
        """The metres of ``heights`` and ``by_eye``."""
        return dict((*self.heights, *self.by_eye))

    def most_m(self, building: str, area: float) -> float:
        """Metres from which the lidar has trees on the outline of a ``building`` of
        ``area`` square metres. Those of ``heights`` are as high as they are."""
        if not self.overgrown or area > _HOUSE_M2 or building in dict(self.heights):
            return math.inf
        return min(max(math.sqrt(area), _HUT_M), _HOUSE_M)

    @property
    def shared_radomes(self) -> set[str]:
        """The buildings with more than one radome."""
        names = [radome.building for radome in self.radomes]
        return {name for name in names if names.count(name) > 1}

    @property
    def domed_parts(self) -> set[str]:
        """Those of ``parts`` that are domes whose width is known."""
        domes = {name for name, _, _, *across in self.moved if across}
        return domes.intersection(self.parts)


_DSN_70M = "Deep Space Network 70-meter/Deep Space Network 70-meter.glb"

# The dishes of the lidar: the longitude and the latitude of the axis, the metres
# across and those up to the rim. All point up there.
_DSS_43 = 148.9812807, -35.4023907, 70, 54

_DSS_34 = 148.9819724, -35.3984590, 34, 28

_DSS_35 = 148.9814645, -35.3957755, 34, 28

_DSS_36 = 148.9785630, -35.3950832, 34, 28

_DSS_45 = 148.9776963, -35.3984354, 34, 27

_DSS_46 = 148.9830896, -35.4049907, 26, 29

_GRTS = 148.9824310, -35.4045040, 10, 9

_CANBERRA_DISHES = _DSS_43, _DSS_34, _DSS_35, _DSS_36, _DSS_45, _DSS_46, _GRTS
# Metres in a degree of longitude there.
_CANBERRA_DEGREE_M = 90_800

# The foot of the dish of 46 m, and where it faces in the photo.
_ARO, _ARO_FACING = (-78.072723, 45.955498), 101

# Dishes that follow the sun, in the photo and in its surface: 44 degrees from the
# zenith.
_ONDREJOV_10M = 14.782603, 49.913361

_ONDREJOV_7M = 14.779724, 49.908578

# The axis of the dish of 25 m, whose rim is 10.9 m from its hinge.
_HANCOCK_25M = -71.98658, 42.933602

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
    heights=(
        # Tanks from after the lidar, as high as their shadows of 2025 say, to about 1 m.
        *(
            (tank, 11)
            for tank in (
                "303b210f-d41d-33f5-941d-657a7d583849",
                "235fb9b9-a72f-37aa-abce-1f8b48094e16",
            )
        ),
        *(
            (tank, 8.5)
            for tank in (
                "c3f2fa0e-c595-31c9-b5cf-871ca3048ea5",
                "d40d71cf-2b38-367f-8b7c-062423e1e5ea",
            )
        ),
        *(
            (tank, 7.5)
            for tank in (
                "a4f82247-fc88-3f2d-9f1b-33829199c140",
                "ffd61be6-ab98-3286-937e-7569e68731c1",
                "4d74bc0d-eb09-39b9-a595-6fe9733a903d",
            )
        ),
        *(
            (tank, 6.5)
            for tank in (
                "25637460-322e-3d66-adcd-ffc25d35ba51",
                "b7248b8e-c30e-3dd4-a689-946d3135f97b",
                "06eb7d22-a999-36e2-9fcc-409f5ecfa7cc",
                "d9e56c98-5ec8-3ac1-9227-33b55502a953",
            )
        ),
        *(
            (tank, 6)
            for tank in (
                "cee7817c-0292-3f28-a1f7-952d43582ba5",
                "b191b252-dbc9-3408-8066-8929bc9d29c2",
            )
        ),
        *(
            (tank, 15)
            for tank in (
                "b56bd2df-fb35-3340-b615-066d4ea19f3b",
                "212e3730-025f-365e-8af0-12bd0c607f52",
            )
        ),
        # Here the lidar has a hall that is gone.
        *(
            (tank, 4)
            for tank in (
                "c2bc6406-ea3e-357f-a98a-a704945f4550",
                "b9c8a182-8fbe-33c2-9b7c-588ae85cc482",
            )
        ),
        # Whole banks as one outline.
        ("2afd00d0-cc08-3eb4-9bc0-e893c8fa9d4b", 8),
        ("61485d4c-bfbc-39f0-820c-c239085a590f", 2.5),
        ("2f3ed6fd-de74-37cb-9f0a-543e0040d462", 2),
        # A ball, by the middle of its roof as the lidar has the others.
        ("af3910b4-eefd-367a-a900-2faa25b12d9a", 21),
        # The photo has only their footings: like the built ones with the same outline.
        *(
            (tank, 11)
            for tank in (
                "23561311-3ac6-30f6-9556-bb468d4d5daf",
                "8ce9b07a-695d-3f0e-9290-414f479451b1",
                "6bc1ca59-4814-32d9-be8d-87b9d5df5665",
                "ae2cae41-7f29-31f4-b1e0-3c553f25538f",
            )
        ),
        *(
            (tank, 8.5)
            for tank in (
                "8c98e94b-7665-3eb7-b4e0-1d1afbec6150",
                "f5fadf90-da82-3689-94f1-1a07d8dab01a",
            )
        ),
    ),
)

WALLOPS = Structures(
    lidar="USGS_LPC_VA_Eastern_ShoreBAA_2015_LAS_2017",
    area=None,
    mapped=Box.of_tiles(14, 9508, 4735, 9519, 4751),
    flights=(
        # The files have the day.
        Flight(
            2025,
            day="2025-06-19",
            walls_m=0.3,
            # From their feet to their tops.
            leans=(
                ("Pad 0A water tower", -0.23, -0.39),
                ("LC-3 water tower", -0.27, -0.42),
                ("Pad 0B lightning mast 1", -0.25, -0.38),
                ("Pad 0B lightning mast 2", -0.25, -0.4),
                ("41017869-9b4d-4b78-a835-dccb5322f207", 0.02, 0.36),
                ("bd679502-b9a4-4717-bfc8-0cdc3a660f0b", 0.04, 0.3),
                # From the walls of the lidar to the roofs of the photo.
                ("ccfb7a24-1e56-4fe8-a5a5-2bdbaab252fe", -0.02, 0.26),
                ("54f566bd-4e3f-4f2e-84c8-c11c0101bb74", -0.02, 0.26),
                ("5a022890-8d46-4aeb-8a21-45ac09e18da2", -0.02, 0.26),
                ("4b54a68c-79e1-46bd-aed4-8ed23f09084b", -0.02, 0.26),
                ("5a299f3d-4af2-4283-950a-431c52ac34a9", -0.02, 0.26),
                ("00e8be8f-34c4-4c35-8180-ee01c5f9ee55", 0, 0.43),
                ("ec2b3e95-f17d-4173-b367-f4396d863a26", 0, 0.43),
                ("6a61bd6b-edc0-48eb-9e5a-f314292eec1f", -0.1, 0.35),
                ("d97e3a07-8a85-4766-825e-72d7b3abbf83", 0.13, 0.45),
                ("28f88872-4779-475e-a24d-0f819a464119", 0.13, 0.45),
                ("e14b12eb-101c-4844-81f7-a539ae8fe708", -0.03, 0.4),
                ("37e4a649-38e9-4063-baef-99d2235f5f83", -0.03, 0.4),
                ("c20e8c8c-95c7-4e83-b36f-20dacdbb5821", -0.03, 0.4),
                ("Mast of the dishes", -0.03, 0.4),
                ("b06b91fa-62e0-4d0f-8a15-f7f0601db90e", -0.05, 0.46),
                ("90d1478d-e63c-4b03-893f-713f0874f903", -0.05, 0.46),
                ("ab5a3f14-f770-48c2-9677-917175695a91", -0.05, 0.46),
                ("676d6813-2f48-4c7a-bb6f-c8f6a8a3aaca", -0.05, 0.46),
                ("6fffadb0-5479-41c3-8881-3600357df49d", 0.12, 0.19),
                ("60c7b6aa-39bd-49ba-bb21-8e6f96a75d7e", -0.01, -0.05),
                ("c60dbeee-349d-4ed3-af3d-60d3d0d258fe", -0.13, -0.33),
                ("1d32f5bb-e0e9-4f41-8f66-9876acb6c32d", -0.13, -0.33),
                ("5e81664f-6c08-4057-a133-9478066fe92f", -0.1, 0.08),
                ("cbeb5479-ab03-4a60-afdc-2313c8aa1594", -0.1, 0.08),
                ("4094444a-f2e9-4f6b-8c09-62716ed107ac", 0.12, -0.02),
                ("61c38c8a-90d3-4363-8f24-94704883ccc3", 0.05, -0.25),
                ("Tower at the south end", 0.08, -0.23),
                ("Mast of 2017", 0.12, -0.22),
                ("Mast in the woods 3", 0.06, -0.28),
                ("3d16a7ba-1281-3e5a-8bde-a2ab45ae9712", 0.12, 0.04),
                ("faa8db0b-908a-3f2d-b758-de9c9f3347f0", -0.06, -0.15),
                ("39a747e9-0fed-39a5-bd3c-6d68826a44a8", 0, -0.34),
                ("1e965e0b-3470-3918-817d-16ecf2924d7c", 0.02, 0.15),
                ("Tank by the runway", 0, -0.19),
            ),
        ),
        Flight(
            2023,
            Seams("2023_Virginia_Image_Dates", _VIRGINIA),
            height_km=9.5,
            cost=0.3,
            walls_m=0.6,
        ),
        Flight(2021, Seams("Seamlines_VA51_2021", _VIRGINIA), height_km=8, cost=0.5),
        Flight(2016, Seams("Virginia2016Seamlines", "UTC"), height_km=7.6, cost=0.8),
    ),
    towers=(
        # Where and as high as the lidar has them.
        *(
            Tower(f"Pad 0A lightning mast {number}", 63, (*place, 1.6))
            for number, place in enumerate(
                (
                    (-75.487943, 37.833886),
                    (-75.487621, 37.834047),
                    (-75.487476, 37.833827),
                    (-75.487739, 37.833703),
                ),
                1,
            )
        ),
        Tower("Tower at the south end", 52, (-75.484889, 37.837828, 13), taper=0.7),
        Tower("Mast in the woods 1", 62, (-75.476197, 37.929344, 4), taper=0.4),
        Tower("Mast in the woods 2", 60, (-75.481669, 37.929465, 1.6)),
        Tower("Mast in the woods 3", 45, (-75.471675, 37.916828, 1.6)),
        Tower("Mast of the dishes", 46.6, (-75.460598, 37.946631, 1.6)),
        # As high as their shadows are long.
        *(
            Tower(f"Pad 0B lightning mast {number}", 65, (*place, 1.6), since=2018)
            for number, place in enumerate(
                ((-75.491640, 37.830886), (-75.491185, 37.830889)), 1
            )
        ),
        # From the obstacle file of the FAA. Its ropes are left out.
        Tower("Mast of 2017", 227, (-75.481684, 37.841831, 2.5), since=2017),
    ),
    water_towers=(
        # Pad 0A, which the map has 6 m too far west.
        WaterTower("Pad 0A water tower", 87, place=(-75.488267, 37.833801), tank=13),
        # LC-3. Its height is from the obstacle file of the FAA, and its foot from
        # its pipe in the photo.
        WaterTower("LC-3 water tower", 86.3, 2025, (-75.489731, 37.832265), 13),
        # As the lidar has them.
        WaterTower("39a747e9-0fed-39a5-bd3c-6d68826a44a8", 32, tank=11),
        WaterTower("3d16a7ba-1281-3e5a-8bde-a2ab45ae9712", 35, tank=12, pillar=True),
        WaterTower("faa8db0b-908a-3f2d-b758-de9c9f3347f0", 39, tank=10, pillar=True),
        WaterTower("1e965e0b-3470-3918-817d-16ecf2924d7c", 44, tank=9, pillar=True),
        WaterTower(
            "Tank by the runway",
            18.5,
            place=(-75.476523, 37.924922),
            tank=12,
            pillar=True,
        ),
    ),
    bare=(
        # The foot of a launch tower that was taken down before 2021.
        "a542091b-f011-4b8e-92ee-3d1ae3f5db07",
        # Gone.
        "cb6d6f4b-8770-4ce5-a9d9-422d027f36f7",
        "154c92a8-46be-47cf-8741-c5532d4d2618",
        # Dishes that turn: no block has their shape.
        "e14b12eb-101c-4844-81f7-a539ae8fe708",
        "37e4a649-38e9-4063-baef-99d2235f5f83",
        "c20e8c8c-95c7-4e83-b36f-20dacdbb5821",
        "a2e493e6-4de9-423a-abca-716b054c0050",
        "12518045-a1e3-4df5-8e28-9c4ffe26a58d",
    ),
    tree_m=38,
    wooded=(
        Box.over(14, -75.4625, 37.951, -75.435, 37.968),
        Box.over(14, -75.4975, 37.918, -75.4765, 37.9349),
        Box.over(14, -75.4985, 37.941, -75.488, 37.953),
        Box.over(14, -75.4827, 37.9407, -75.4821, 37.9412),
    ),
    rebuilt=True,
    # The large ones that are more than 3 m off.
    moved=(
        ("ca3b052a-6694-455a-b9e2-9201965f92be", 4.2, -7.2),
        ("a1a38af2-a0c9-480c-92ed-215e8537e71b", 3.8, -4.8),
        ("6747d3da-6e7d-49f1-9bb2-3c38d665eec6", 2.4, -5.4),
        ("28f88872-4779-475e-a24d-0f819a464119", 3.8, -6.0),
        ("b801e4d4-0e80-4d6e-8800-ad48ecf7301f", 0.9, -3.6),
        ("ec2b3e95-f17d-4173-b367-f4396d863a26", 3.8, -3.6),
        ("d4065040-961b-4a55-a09c-522b22dc5f80", -0.5, -4.2),
        ("b26324b0-3dc7-46d7-a554-991a1cee3b4e", 0.0, -4.8),
        ("340beddd-ddbd-4369-8c7a-fa1bedf39a85", 0.5, -4.2),
        ("4b54a68c-79e1-46bd-aed4-8ed23f09084b", 1.9, -5.4),
        ("ccfb7a24-1e56-4fe8-a5a5-2bdbaab252fe", 4.7, -5.4),
        ("99fd23fd-7fbf-488b-8b19-9f6abc736b9d", 1.9, -3.6),
        ("54f566bd-4e3f-4f2e-84c8-c11c0101bb74", 5.7, -6.6),
        ("c42be81e-5eda-49ee-9b21-38194afba55c", 1.9, -4.2),
        ("475653e7-6898-4dfc-b009-ad4baad6443b", 3.3, -6.6),
        ("9bb4200e-6341-41b3-9870-2f15736e4b5f", 1.9, -4.8),
        ("3595366a-b938-41d8-ad65-59cf1647aaa6", 2.8, -4.8),
        ("8ec9b8e2-b0fe-46f4-9a71-83a121cb069a", 3.8, -5.4),
        ("cf7f2c23-aa00-4f7e-97bb-1a8aa0c844b1", 3.8, -6.6),
        ("496501e6-eb44-42cb-bbba-9b0d2b1db1cb", 2.8, -5.4),
        ("1e24f534-fe1c-4fb1-ab86-e32fbb0c18d9", 4.2, 2.4),
    ),
)

MAHIA = Structures(
    lidar="NZ23_Hawkes",
    area=None,
    mapped=Box.of_tiles(14, 32570, 11762, 32577, 11769),
    flights=(
        # Between 19 November 2025 and 1 April 2026. Both are finer than the
        # pixels that are kept.
        Flight(
            2025,
            day="2026-01-25",
            walls_m=0.6,
            # The outlines of the farm and the lighthouse are some metres off.
            leans=(
                ("c03d7c1a-1bc3-4c3c-ad20-1978836f52e9", 0.16, 0),
                ("f8100268-eddc-42d5-b8fb-4a6db7042df7", 0.16, 0),
                ("dc438361-60e9-464a-834b-66b8bae0dad7", 0.16, 0),
                ("f9722411-4df4-4ed1-94f8-c8137666871f", 0.1, 0.04),
                ("734cd084-77bf-4bee-bba6-fe5d99d014f0", -0.27, 0),
            ),
        ),
        Flight(2023, day="2023-12-15", cost=0.3, walls_m=0.6),
    ),
    heights=(
        # The launch tables, as the lidar has them. The map has the arms beside the
        # rockets up, and they lie down in the photo.
        ("0a518bde-142f-4c6c-8c95-a458e54fde34", 5),
        ("21041f0d-0c0b-4231-933e-8ef82795b0c4", 5),
    ),
    moved=(
        ("dfb1a739-bbae-4cc5-966c-189eb5d526ac", 0.0, -3.0),
        ("c03d7c1a-1bc3-4c3c-ad20-1978836f52e9", 0.5, -2.4),
        ("eed4d9e7-9db0-4a77-bfaa-14a84c98f26f", 1.4, -3.6),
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
        # Tanks from after the lidar, as high as their shadows of 2026 say, to 1 or 2 m.
        *(
            (tank, 8)
            for tank in (
                "4008d81f-0345-3f8b-b864-66fb304c7f1f",
                "beb3fc86-4a2e-3c2d-bc7f-4fe37a313555",
                "f99d90d6-241f-3d0c-8ac3-3d948f2a6a9a",
                "c3ee5c0d-14b7-3fee-893f-5c16c7ad1fa7",
                "d493469e-cc4a-32df-88b6-98ff82ee575d",
                "d9dfb132-0189-3cba-88b5-831558002c58",
                "8e09ed9e-3d19-3283-b0b4-a084bb36ab7c",
                "d39deb32-756e-3510-aa28-5f34113a0a31",
                "4eb752f8-b822-3da3-a847-4d533e441ceb",
                "625796ba-82a9-3ef6-8ce0-8d2d960703c8",
                "c35ff2f8-85d0-307a-8bfa-cf40646e55ea",
                "9304ba46-2eea-39d4-9d04-ad70f27eabad",
                "de6fd691-ae70-3e1e-9249-3770781e935d",
            )
        ),
        *(
            (tank, 6)
            for tank in (
                "a8314b16-8001-3766-a70f-1b9918821520",
                "88a2870d-b26b-31c9-ba9b-232b75f8eee6",
                "d9e04b0b-28d2-3df0-89f3-96d741a0a1cc",
                "6260fc2b-8767-38b2-90ad-ca76fb78de6d",
                "3c2eb4a6-59b8-3a32-98a9-0bb3369ab8bb",
                "7aea97e7-59b3-3db6-8fdb-f9aa9b221917",
                "cc47fc19-4d4e-34a8-af39-1c279c34205a",
                "0da31c24-03a4-3313-a3e3-d857511d6766",
                "d63e28c0-ef42-3045-be44-6a4fb104238a",
                "420e73fa-6c84-3223-bf6f-eba5c36520aa",
                "9eb6b030-5419-3b03-8612-f0bba8fd6583",
            )
        ),
        *(
            (tank, 9.5)
            for tank in (
                "a2781c59-0ca7-3581-9865-5009957a5453",
                "4db9a281-e052-3a7e-82ea-536049eda23d",
            )
        ),
        ("05e4abd4-d5ff-36bf-bca1-e5bd393561de", 13),
        # Probably of the bank that the lidar has, beside this outline.
        ("8ad281d6-30b7-3245-91c5-ea61552afd58", 5.6),
        # Not in the photo, and the lidar has taller tanks that are gone: as that bank.
        ("4c5b213b-b392-3f1b-8993-8f6697d5a306", 5.6),
        ("dafc72e2-ecfa-3ca0-a203-2fed46276a58", 5.6),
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
    heights=(
        # Tanks from after the lidar, as high as their shadows of 2024 say, to about 1 m.
        *(
            (tank, 9.5)
            for tank in (
                "ef1768b7-e1d2-3bc2-a0f2-1038d200d240",
                "9d4f0c39-08cb-3b63-8607-76e5926e0931",
                "a490c99f-d55f-35aa-aa6f-2b9f8cb3b9c3",
                "8ad8aca9-5f2d-3ad1-9b2e-4414030a8b76",
                "0d9223c0-fd98-3788-baf3-afa6c302ca36",
            )
        ),
        *(
            (tank, 7)
            for tank in (
                "c216ad2c-b73a-37ef-8ee5-4314131bb479",
                "1489489e-4de4-38c9-b7ae-82332fa97ac9",
                "23b8e8e9-6dea-3872-8453-4ef409d51e94",
                "e1bb0abf-07e8-3d3b-933d-3d6c1b590d7a",
                "99e5f3cd-0db2-34eb-837f-f131dc25bf34",
                "46cab467-17fc-3bb5-91ec-5b8b210db291",
            )
        ),
        ("b9883c5a-5cfe-3916-9ec1-3c989cc1c832", 4.5),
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

KITT_PEAK = Structures(
    lidar="AZ_BrawleyRillito_TL_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6220, 5279, 6230, 5287),
    flights=(
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=12,
            exposures=True,
            east_west=True,
            walls_m=0.3,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=6.8, cost=0.5),
        Flight(2019, Seams("AZ_Seamlines2019", _ARIZONA), height_km=3.75, cost=0.6),
        Flight(2017, Seams("AZ2017_Seamlines", _ARIZONA), height_km=5, cost=0.7),
    ),
    # The McMath-Pierce.
    solar_telescopes=(
        SolarTelescope(
            "618b2ff8-cb24-4ae0-8759-4ed62465a1ce",
            (-111.595368, 31.958490),
            width=11,
            height=31,
            mirror=38,
            heading=180,
            slope=32.2,
            tube=11.2,
            start=9.3,
            top=33.5,
        ),
    ),
    bare=(
        "00519807-ff8e-41e3-81a8-c2e8f3166046",  # a rock
        "53f22f66-d6a6-4bf3-922f-d35e21fada3a",  # the dish of the VLBA, which turns
        "e358d3d3-3960-431e-8076-ebf46a2f0317",  # the next one again
        "d233f722-0af7-4b80-bcde-4e5ab5ce6496",  # a storage tank again
    ),
    # DSN's 34 m antenna stands in for the 25 m one of the VLBA. The lidar has the
    # place, and the photo the heading.
    models=(
        Model(
            _DSN_34M,
            lon=-111.6124145,
            lat=31.9562988,
            height=None,
            heading=140,
            scale=25 / 34,
            pictured=(-111.6123682, 31.9562350, 32),
        ),
    ),
    moved=(("e90d24da-0f30-42a7-8da0-914b8a51943b", -5, -1.6),),
    # Crowns have a median of 0.35 north of the summit, and 0.07 to 0.10 where it
    # burnt in June 2022.
    alive=0.22,
    fitted=True,
    hilly=True,
    domes=True,
)

MAUNAKEA = Structures(
    lidar="HI_Hawaii_Island_2017",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 2228, 6383, 2237, 6393),
    flights=(
        Flight(
            2022,
            # Of the USDA's seams, whose strips go to the south-east.
            day="2022-11-10",
            # The sun at 10:11 there.
            shadows=((-155.4722, 19.826, -0.67, 0.82),),
            # From the domes of the lidar to those of the photo: their shutters
            # mislead the search.
            leans=(
                ("1689808a-9841-4718-b970-e621f2c1d53b", 0.2, 0.27),  # Keck I
                ("d0134294-1a4a-4028-a1e0-b79b0a4abb90", 0.25, 0.33),  # Keck II
                ("f5c9e959-b80d-4bb3-8b84-b371159457a4", 0.22, 0.3),
                ("da54c508-ec87-4cfd-8a54-1b9dda6f5a6d", 0.17, 0.35),  # the IRTF
                ("a53faee5-b201-46b7-a547-70b0a1b15997", 0.39, 0.54),  # the CFHT
                ("e620becd-e375-4480-9425-593a3ca25216", 0.34, 0.52),  # Gemini North
                ("6d59c697-3ede-40ec-8c92-f0b2c56b88da", 0.34, 0.52),
                (
                    "8c7a6c0d-21d6-4c50-8d2b-b195c5d84cb7",
                    0.31,
                    0.27,
                ),  # the 2.2 m of the university
                ("2b34edb1-9192-42e7-8832-0cfcdb065548", 0.31, 0.27),
                ("b51268e4-8963-4d66-9cce-335c963d1802", 0.3, 0.27),  # the UKIRT
                ("693e68e6-ea8c-4f58-b795-f81fa17486d8", 0.15, 0.1),
            ),
        ),
    ),
    # What the lidar of 2017 has: domes of steel, or that the map has too small.
    moved=(
        ("1689808a-9841-4718-b970-e621f2c1d53b", -0.7, -7.8, 37),  # Keck I
        ("d0134294-1a4a-4028-a1e0-b79b0a4abb90", -1.2, -8.1, 37.4),  # Keck II
        ("f5c9e959-b80d-4bb3-8b84-b371159457a4", -1, -7.8),  # what is between them
        ("e620becd-e375-4480-9425-593a3ca25216", -3.8, -9.9, 38),  # Gemini North
        (
            "8c7a6c0d-21d6-4c50-8d2b-b195c5d84cb7",
            -0.9,
            -5.9,
            17.6,
        ),  # the 2.2 m of the university
        (
            "a2313c43-23aa-447a-baf9-73e159217fb2",
            1.7,
            9.4,
            19.4,
        ),  # the Caltech Submillimeter Observatory
    ),
    bare=(
        # The dishes of the Submillimeter Array, which move from pad to pad.
        "19dc5aa1-9a5d-44d3-a7c7-f13746dc28b0",
        "40d82b62-24ab-459e-8bb6-105e18f0ff5a",
        "40dc3182-75c9-4d98-a5a9-a618b5ebfb40",
        "4383fceb-678f-4697-ae26-014ed24d2531",
        "57e3a66b-7392-4dce-9b9a-aeaae90e3020",
        "62a203b0-7ca7-4941-94c6-650e5c86640c",
        "6936ec08-4dd6-4630-a63b-4297152e3f93",
        "6e9de614-0ed0-4582-b003-f09c74e42822",
        "a67c2705-9f45-42bb-b457-beb3117fbd46",
        "a9f7647b-c644-4950-bfb7-a383d37ff509",
        "dda0bf02-454e-4928-b6c1-cf449e830b97",
        "ec5b57f1-1665-4e58-b3bc-08a46e06b570",
        "ae2e2baa-1f96-4ef8-a2e6-13230e814a7a",  # the dish of the VLBA, which turns
        "60b24120-1672-41a2-aefb-467876928496",  # a cut in the ground beside Keck
        "2091787b-7504-4321-a39d-e3be66a896b2",  # nothing, beside the 2.2 m
    ),
    # As at Kitt Peak.
    models=(
        Model(
            _DSN_34M,
            lon=-155.4554868,
            lat=19.8013693,
            height=None,
            heading=0,
            scale=25 / 34,
            pictured=(-155.455498, 19.80134, 32),
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

HALEAKALA = Structures(
    lidar="HI_NOAAMauiOahu_2_B20",
    area=None,
    mapped=Box.of_tiles(14, 2157, 6303, 2164, 6310),
    flights=(
        Flight(
            2022,
            day="2022-01-08",
            # The sun at 10:53 there.
            shadows=((-156.2571, 20.7083, -0.59, 0.99),),
        ),
    ),
    # The dome of the Inouye is a part of its building.
    parts=("f93801e4-495d-337b-9393-fe455b06e8b0",),
    # What the lidar of 2020 has.
    moved=(
        ("185c3847-689b-4d0a-8149-dd208a8134d7", 5.3, -1.2),  # the Inouye
        ("f93801e4-495d-337b-9393-fe455b06e8b0", 4.5, -0.6, 28),
        ("332dbd14-0eae-4df5-a754-0c581911d1ac", 5, 0.7),  # Pan-STARRS
        ("fe55c41a-d3df-4801-9973-6189ea823111", 5, 0.7),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

PALOMAR = Structures(
    # The other has the slopes in the south.
    lidar="CA_SanDiego_2015_C17_1",
    older_lidar="USGS_LPC_CA_E_SanDiegoCo_2016_LAS_2017",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5742, 5152, 5751, 5160),
    flights=(
        Flight(
            2022,
            Seams("Seamlines_ca06_2022", _CALIFORNIA),
            height_km=2.5,
        ),
        Flight(
            2024,
            Seams("2024_California_Image_Dates", _CALIFORNIA),
            height_km=2.8,
            cost=0.3,
        ),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=4.3,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=3.5,
            cost=0.6,
        ),
    ),
    water_towers=(
        WaterTower("Water tower", 30, place=(-116.862051, 33.358072), tank=7.6),
    ),
    bare=("92fd43d3-b891-4bdd-b09d-070979947f23",),  # the large tank again
    tree_m=40,
    fitted=True,
    hilly=True,
    domes=True,
)

MOUNT_WILSON = Structures(
    lidar="CA_LosAngeles_1_B23",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5633, 5073, 5642, 5080),
    flights=(
        Flight(
            2022,
            Seams("Seamlines_ca06_2022", _CALIFORNIA),
            height_km=2.5,
        ),
        Flight(
            2024,
            Seams("2024_California_Image_Dates", _CALIFORNIA),
            height_km=2.2,
            cost=0.3,
        ),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=4.3,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=3.4,
            cost=0.6,
        ),
    ),
    # Where and as wide as the lidar has it.
    towers=(
        Tower(
            "Frame of the 150-foot solar telescope",
            height=45,
            foot=(-118.058647, 34.224508, 11),
            taper=0.45,
        ),
    ),
    bare=(
        "a31b884e-7ea2-448c-97df-9140ebba6f6a",
    ),  # the frame again, with the shed at its foot
    tree_m=48,
    fitted=True,
    hilly=True,
    domes=True,
)

LICK = Structures(
    lidar="CA_SantaClaraCounty_2020",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5307, 4789, 5316, 4796),
    flights=(
        Flight(
            2024,
            Seams("2024_California_Image_Dates", _CALIFORNIA),
            height_km=3.2,
        ),
        Flight(
            2022,
            Seams("Seamlines_ca06_2022", _CALIFORNIA),
            height_km=3.2,
            cost=0.3,
        ),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=5.5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=6,
            cost=0.6,
        ),
    ),
    # Crowns have a median of 0.36 to 0.40 north of the ridge, and 0.13 where it burnt in
    # August 2020. Shrubs that grew back are under 0.25.
    alive=0.25,
    fitted=True,
    hilly=True,
    domes=True,
)

MCDONALD = Structures(
    lidar="TX_WestTexas_B7_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6911, 5395, 6920, 5403),
    flights=(
        Flight(
            2024,
            Seams("2024_Texas_Image_Dates", _TEXAS),
            height_km=4,
            off_km=0.2,
        ),
        Flight(
            2020,
            Seams("Seamlines_tx48_2020", _TEXAS),
            height_km=2,
            off_km=-0.2,
            cost=0.3,
        ),
        Flight(
            2022,
            Seams("Texas_2022_Image_Dates", _TEXAS, layer=1),
            height_km=6.5,
            off_km=-0.2,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("TX_2018Seamlines", _TEXAS),
            height_km=5.25,
            off_km=-0.4,
            cost=0.7,
        ),
    ),
    # What aligns the mirror of the Hobby-Eberly, as the lidar has it.
    water_towers=(
        WaterTower(
            "Center of curvature tower",
            32,
            place=(-104.014565, 30.681459),
            tank=4.4,
            pillar=True,
        ),
    ),
    bare=(
        "4eb107f4-6769-4318-aab9-489c57f9434b",  # ground beside a new dish
        "5170ff55-9d8a-4ecb-8308-6178b93ce06e",  # a pool
        "2e5f709f-7d14-4516-9fd5-24b1252c1a16",  # a yard
        "feda0584-d9a9-4fa1-9745-075d8df10404",  # the next one
        "bbb6ae59-2ba6-4d67-810f-4dfa00990403",  # a fence
    ),
    # Where the lidar has the balls: that of the Hobby-Eberly, which the map has too
    # small, and that of the Harlan J. Smith, hidden by its shutters.
    moved=(
        ("2b208c61-044e-48fd-b6f3-36eda0cf007d", -2.5, 4.1, 29.4),
        ("df4d135f-cc13-4a4f-a77a-17ce76198f8a", 1.7, 2.1, 24),
    ),
    annexed=(
        "2b208c61-044e-48fd-b6f3-36eda0cf007d",
        "df4d135f-cc13-4a4f-a77a-17ce76198f8a",
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

APACHE_POINT = Structures(
    lidar="NM_SouthEast_B4_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6748, 5204, 6756, 5211),
    flights=(
        Flight(
            2024,
            Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=8,
            walls_m=0.3,
        ),
        Flight(
            2022, Seams("Seamlines_NM35_2022", _NEW_MEXICO), height_km=7.5, cost=0.4
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=3.9,
            cost=0.5,
        ),
    ),
    # As the lidar has it: the map has it 5 m off.
    water_towers=(
        WaterTower("Sunspot water tower", 36.5, place=(-105.819471, 32.789706), tank=7),
    ),
    cones=(
        # The Dunn, whose top is north-west of the middle of its foot.
        Cone(
            "ea33db89-12b8-41c6-b898-e39c2f0d54b7",
            (-105.820515, 32.787294),
            sides=8,
            foot=19.2,
            top=7.4,
            start=1,
            height=38.6,
            over=(-1.1, 2.4),
        ),
        # The Evans.
        Cone(
            "43fac8d0-8714-4547-b50d-690d1ba5b81a",
            (-105.819276, 32.786734),
            sides=24,
            foot=19,
            top=1,
            start=4.7,
            height=13.9,
        ),
    ),
    # Three huts whose outlines have crowns alone.
    wooded=(
        Box.over(14, -105.8151, 32.7896, -105.8148, 32.7898),
        Box.over(14, -105.8202, 32.7897, -105.8199, 32.7899),
        Box.over(14, -105.8198, 32.7805, -105.8196, 32.7807),
    ),
    tree_m=40,
    fitted=True,
    hilly=True,
    domes=True,
)

# The place and the metres across of the dishes of 26, 20 and 14 m, which all point
# up in the photo.
_GREEN_BANK_DISHES = (
    (-79.828173, 38.435872, 25.9),
    (-79.843352, 38.429542, 25.9),
    (-79.852448, 38.425740, 25.9),
    (-79.825516, 38.436839, 20.0),
    (-79.822396, 38.433297, 13.7),
)
# The dish of the 100 m telescope, and its arm in steps up to the receivers.
_GBT_STOOD = (
    Stood(2022, -79.83993, 38.43309, 110, 70),
    Stood(2022, -79.83937, 38.43325, 50, 97),
    Stood(2022, -79.83966, 38.43317, 34, 120),
    Stood(2022, -79.83985, 38.43311, 30, 136),
    Stood(2020, -79.83981, 38.43292, 106, 70),
    Stood(2020, -79.83983, 38.43308, 106, 70),
    Stood(2020, -79.83986, 38.43344, 54, 97),
    Stood(2020, -79.83984, 38.43325, 34, 120),
    Stood(2020, -79.83983, 38.43308, 30, 136),
    Stood(2016, -79.83993, 38.43309, 110, 70),
    Stood(2016, -79.83937, 38.43325, 50, 97),
    Stood(2016, -79.83966, 38.43317, 34, 120),
    Stood(2016, -79.83985, 38.43311, 30, 136),
)

GREEN_BANK = Structures(
    lidar="USGS_LPC_WV_FEMA_R3_East_2016_LAS_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 9112, 4690, 9121, 4697),
    flights=(
        Flight(
            2022,
            Seams("Seamlines_wv54_2022", _VIRGINIA),
            height_km=3.3,
            off_km=0.3,
        ),
        Flight(
            2020,
            Seams("2020_West_Virginia_Image_Dates", _VIRGINIA),
            height_km=4.4,
            cost=0.4,
        ),
        Flight(
            2016, Seams("WestVirginia2016Seamlines", "UTC"), height_km=6.5, cost=0.7
        ),
    ),
    # On the rails beside the dish of 43 m.
    towers=(Tower("Service tower", height=20, foot=(-79.83498, 38.43783, 10)),),
    water_towers=(
        WaterTower("b011bcd5-b3c6-3887-b483-ea00c67f1f25", height=39, tank=11),
    ),
    # The dishes, each of which is a model or only in the photo.
    bare=(
        "b16af0da-d3d9-40c1-87f4-d09705457844",
        "bb7298af-a6b7-48d0-8af9-392d96df8372",
        "4f784c41-1f82-4543-b48f-3a7f10cbc21c",
        "2339875b-3d83-4a1f-91cd-bfb629999266",
        "42e9d473-96e2-4dd2-8b67-417c60d7ad43",
        "4993e153-e18d-4503-bfcf-8c82cb9275cd",
        "f3e65d2c-91dc-4d14-ac41-bdbf7c4fa371",
        "1ac76c94-ea19-48e3-bdbc-b17bfe1e92af",
        "bdce0372-c9d8-4706-acd6-7aa4afb19bad",
        "4b0da48b-bd9e-4266-a624-84e9d3db7515",
    ),
    models=(
        Model(
            "Green Bank Telescope.glb",
            lon=-79.83983,
            lat=38.43312,
            height=None,
            heading=160,
            scale=1,
            tip=-12,
        ),
        *(
            Model(_DSN_34M, lon, lat, height=None, heading=0, scale=across / 34)
            for lon, lat, across in _GREEN_BANK_DISHES
        ),
    ),
    stood=(
        *_GBT_STOOD,
        *(
            Stood(year, lon, lat, across + 2, across)
            for year in (2022, 2020, 2016)
            for lon, lat, across in _GREEN_BANK_DISHES
        ),
        # In the lidar, these are no trees. That of 43 m stays in the photo.
        Stood(2018, -79.83983, 38.43312, across=180, height=148),
        Stood(2018, -79.83584, 38.43756, across=60, height=48),
    ),
    moved=(("b011bcd5-b3c6-3887-b483-ea00c67f1f25", 7.3, -2.6),),
    tree_m=42,
    fitted=True,
    hilly=True,
    domes=True,
)

# The arms to the north, the east and the west: where the axes of their dishes point,
# from the shadows of the legs over them, and the places 4, 8 and so on to 36, where
# the dishes stand in the photo.
_VLA_ARMS = (
    (
        66,
        (
            (-107.618461, 34.080024),
            (-107.618746, 34.082731),
            (-107.619160, 34.086670),
            (-107.619687, 34.091684),
            (-107.620319, 34.097689),
            (-107.621144, 34.105520),
            (-107.621872, 34.112436),
            (-107.622784, 34.121094),
            (-107.623784, 34.130564),
        ),
    ),
    (
        185,
        (
            (-107.616886, 34.078252),
            (-107.613582, 34.076970),
            (-107.608811, 34.075117),
            (-107.602728, 34.072758),
            (-107.595448, 34.069932),
            (-107.587043, 34.066668),
            (-107.577571, 34.062989),
            (-107.567077, 34.058912),
            (-107.555600, 34.054451),
        ),
    ),
    (
        308,
        (
            (-107.619655, 34.078072),
            (-107.622680, 34.076374),
            (-107.627047, 34.073922),
            (-107.632607, 34.070800),
            (-107.639266, 34.067061),
            (-107.646954, 34.062744),
            (-107.655618, 34.057876),
            (-107.665216, 34.052483),
            (-107.675712, 34.046583),
        ),
    ),
)

VLA = Structures(
    lidar="NM_SouthCentral_B9_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6581, 5083, 6596, 5094),
    flights=(
        Flight(
            2024,
            Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=8,
            walls_m=0.3,
        ),
        Flight(
            2022, Seams("Seamlines_NM35_2022", _NEW_MEXICO), height_km=7.5, cost=0.4
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=4,
            cost=0.5,
        ),
    ),
    models=tuple(
        Model(_DSN_34M, lon, lat, height=None, heading=heading, scale=25 / 34)
        for heading, arm in _VLA_ARMS
        for lon, lat in arm
    ),
    stood=tuple(
        Stood(year, lon, lat, across=26, height=27)
        for year, places in (
            (2024, slice(None)),
            (2022, slice(1, None, 2)),
            (2020, slice(4)),
        )
        for _, arm in _VLA_ARMS
        for lon, lat in arm[places]
    ),
    fitted=True,
)

YERKES = Structures(
    lidar="USGS_LPC_WI_SEWRPC_2017_LAS_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 8319, 4313, 8327, 4320),
    flights=(
        Flight(
            2024, Seams("2024_Wisconsin_Image_Dates", _TEXAS), height_km=6.5, off_km=0.8
        ),
        Flight(2022, Seams("Seamlines_WI55_2022", _TEXAS), height_km=6.5, cost=0.3),
        Flight(
            2020,
            Seams("2020_Wisconsin_Image_Dates", _TEXAS),
            height_km=6.75,
            off_km=-0.4,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("WI_2018_ImageDates", _TEXAS),
            height_km=5.75,
            off_km=0.4,
            cost=0.7,
        ),
    ),
    # Where the lidar has them: the dome of the refractor, and the rest of the building.
    moved=(
        ("a88eed18-8b5f-442f-82b8-4c68521d4fcf", 4.2, 0.5, 28),
        ("7660396b-6b5a-4d33-9a10-eb134bcd9ac6", 3, 0.6),
    ),
    # Those of the building, and of a hut to the south.
    unmapped_domes=(
        ("North-east dome", -88.5559027, 42.5705495, 8.4),
        ("South-east dome", -88.5559007, 42.5701553, 9),
        ("South dome of the hut", -88.5573185, 42.5693993, 5.4),
        ("North dome of the hut", -88.5573195, 42.5695320, 5.4),
    ),
    tree_m=38,
    fitted=True,
)

ARECIBO = Structures(
    # Of 2018, when the platform still hung over the dish.
    lidar="USGS_LPC_PR_PRVI_D_2018",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 10304, 6518, 10311, 6525),
    flights=(
        Flight(
            2022,
            day="2022-10-18",
            # The sun at 9:21 there, from the shadows of the towers.
            shadows=((-66.7527, 18.3442, -1.06, 0.61),),
            # From the steps of the towers.
            leans=(
                ("Tower 12", 0, -0.2),
                ("Tower 4", 0, 0.17),
                ("Tower 8", 0, 0.18),
            ),
        ),
    ),
    # The steps are those of the lidar, up to where the photo shows that the towers
    # broke when the platform fell.
    towers=(
        Tower(
            "Tower 12",
            height=60.5,
            foot=(-66.7525954, 18.3461443, 7.8),
            cross=Cross(
                heading=3,
                arm=2.2,
                steps=((3.9, 22.5), (3, 41.5), (2.2, 60.5)),
                slab=(13, 3.5),
            ),
        ),
        Tower(
            "Tower 4",
            height=60.8,
            foot=(-66.7509960, 18.3431750, 7.8),
            cross=Cross(
                heading=34.5,
                arm=2.2,
                steps=((3.9, 22.8), (2.9, 41.8), (2.2, 60.8)),
                slab=(13, 3.8),
            ),
        ),
        Tower(
            "Tower 8",
            height=78.3,
            foot=(-66.7544877, 18.3433362, 11.4),
            cross=Cross(
                heading=-26,
                arm=2.2,
                steps=((5.7, 22.3), (4.7, 41), (3.8, 59.8), (2.9, 78.3)),
                slab=(16, 3.8),
            ),
        ),
    ),
    bare=(
        "987384da-2e1c-48ee-8e28-2c336e176686",  # what is left of the dish
        "04b9b17c-2835-494e-88cd-62c9fb0a346b",  # the dish of 12 m
        # The slabs of the towers.
        "ca04d2eb-ffe1-40b8-aa30-f91f94ffd381",
        "64940787-9e1b-4df1-ba62-6e4bb96796a2",
        "80487c8a-5d02-473d-a61b-99ed1208c65e",
        "7bd109cc-23ea-4506-8763-1df5574664be",  # a part of the offices again
        # Trees, where the photo and the lidar have no building.
        "20177a41-5037-4c73-abc4-7c423002ce96",
        "5b52bb8f-956c-496d-9730-f7ee4419e141",
        "609e110a-dfe5-4986-a06a-651935c3a5aa",
        "76afde6e-e287-40ea-9b44-3234044a1377",
        "91d615e1-6db0-40b1-9ab3-c7570fb08199",
        "c62d2a70-a2b4-468b-8745-8ba8d76d7dbd",
    ),
    # A narrow roof that the search takes for the trees beside it.
    moved=(("3a2dbb52-2f4a-49ac-a8a0-23059cd205b2", 0.5, -0.5),),
    # The dish of 12 m, with the place from the lidar and the pose from the photo.
    models=(
        Model(
            _DSN_34M,
            lon=-66.751566,
            lat=18.348325,
            height=None,
            heading=206,
            scale=12 / 34,
            tip=60,
        ),
    ),
    stood=(
        Stood(2022, -66.7525954, 18.3461443, across=9, height=61),
        Stood(2022, -66.7509960, 18.3431750, across=9, height=61),
        Stood(2022, -66.7544877, 18.3433362, across=12, height=79),
        Stood(2022, -66.751578, 18.348300, across=14, height=11),
        # The dish and the platform, in the lidar alone.
        Stood(2018, -66.752695, 18.344222, across=314, height=170),
        # Where its cables, and the way to it, hung as low as trees.
        *(
            Stood(2018, lon, lat, across=across, height=40)
            for lon, lat, across in (
                (-66.755014, 18.343075, 18),
                (-66.755234, 18.342919, 15),
                (-66.755320, 18.342890, 14),
                (-66.752522, 18.346739, 11),
                (-66.752742, 18.345820, 13),
                (-66.752742, 18.345920, 13),
                (-66.750776, 18.343032, 6),
                (-66.750626, 18.342954, 6),
                (-66.750524, 18.342874, 6),
                (-66.750182, 18.342638, 13),
            )
        ),
    ),
    tree_m=40,
    fitted=True,
    hilly=True,
)

MOUNT_GRAHAM = Structures(
    lidar="USGS_LPC_AZ_VerdeKaibab_B1_2018_LAS_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6377, 5211, 6385, 5218),
    flights=(
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=12,
            exposures=True,
            east_west=True,
            walls_m=0.3,
        ),
        Flight(2019, Seams("AZ_Seamlines2019", _ARIZONA), height_km=3.75, cost=0.4),
        Flight(2017, Seams("AZ2017_Seamlines", _ARIZONA), height_km=2.6, cost=0.5),
    ),
    # The Large Binocular Telescope: the search takes the base of its box for ground.
    moved=(("bab8497b-fc42-4ffe-9e24-01f48809ed6b", 0, 0),),
    traced=(
        # The Submillimeter Telescope, whose building turns.
        (
            "2a7f8ea9-ac3a-48dc-9fea-496785d32a6d",
            (
                (-109.891320, 32.701670),
                (-109.891170, 32.701670),
                (-109.891144, 32.701631),
                (-109.891144, 32.701566),
                (-109.891162, 32.701545),
                (-109.891307, 32.701534),
                (-109.891324, 32.701566),
                (-109.891324, 32.701638),
            ),
        ),
    ),
    steady=True,
    tree_m=30,
    # Crowns have a median of 0.20 around the telescopes, and 0.08 where it burnt in
    # June 2017.
    alive=0.15,
    fitted=True,
    hilly=True,
    domes=True,
)

# The dishes of VERITAS where the lidar has them, 12 m wide, parked: their middle, and
# where they face.
_VERITAS = (
    (-110.952064, 31.675527, 16),
    (-110.952753, 31.675087, 11),
    (-110.951899, 31.674535, 7),
    (-110.950946, 31.674901, 0),
)


def _behind(
    lon: float, lat: float, facing: float, metres: float
) -> tuple[float, float]:
    """The foot of a dish so many metres behind its middle."""
    angle, degrees = math.radians(facing), metres / DEGREE_M
    east, north = degrees * math.sin(angle), degrees * math.cos(angle)
    return lon - east / math.cos(math.radians(lat)), lat - north


WHIPPLE = Structures(
    lidar="AZ_CochiseCounty_1_2020",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6281, 5304, 6295, 5312),
    flights=(
        Flight(
            2025,
            day="2025-08-04",
            # From the roofs of the lidar to those of the photo.
            leans=(
                ("5a9e4f1c-c42b-4fe8-9f6d-3968355985b4", -0.1, -0.08),  # MMT
                ("53b243c6-499d-3651-ad58-336a613d719d", -0.04, -0.06),
                ("5ae932b4-298d-4f08-b68a-7f730ad77f12", 0, 0),  # VERITAS
            ),
            # The sun at 10:10 and at 10:33 there.
            shadows=(
                (-110.88, 31.685, -0.67, 0.2),
                (-110.952, 31.675, -0.54, 0.22),
            ),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=12,
            exposures=True,
            east_west=True,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=2.5),
    ),
    # The domes of the 1.5 m and the 1.2 m telescope are on one building.
    parts=(
        "53b243c6-499d-3651-ad58-336a613d719d",
        "366b2c4d-2bd8-300f-b3a0-ea3e7f094ffc",
    ),
    moved=(
        ("53b243c6-499d-3651-ad58-336a613d719d", 0, 0, 8.7),
        ("366b2c4d-2bd8-300f-b3a0-ea3e7f094ffc", 0.5, 0.4, 6.6),
        # On the map as in the photo. Trees and slopes mislead the search.
        ("471e9ad0-8397-4659-af18-f52cf5191823", 0, 0),
        ("88d8d908-a25c-465b-9788-e0d0b22fb9f7", 0, 0),
    ),
    traced=(
        # The MMT, whose building turns, as it stands in the photo.
        (
            "5a9e4f1c-c42b-4fe8-9f6d-3968355985b4",
            (
                (-110.885311, 31.688962),
                (-110.885079, 31.688962),
                (-110.885079, 31.688782),
                (-110.885311, 31.688782),
            ),
        ),
    ),
    # Two tanks that the map has as buildings too.
    bare=(
        "806ed1f6-20ab-46f2-a050-a9a34b57f027",
        "a751e4b9-ca88-46b2-b071-a9f69dd75718",
    ),
    # In the lidar.
    heights=(
        # Beside MEarth, with its roof rolled off to the south there.
        ("88d8d908-a25c-465b-9788-e0d0b22fb9f7", 3.6),
        ("e16e3f98-9a0c-338d-814d-9c017856b632", 6.1),
        ("3d69874d-2329-371c-9f82-a13f7af0fdc1", 7.9),
    ),
    # From its shadow: the lidar is older.
    by_eye=(("320f75fa-997b-4c5c-8e19-96f021b0154e", 2.4),),
    # DSN's 34 m antenna stands in for them.
    models=tuple(
        Model(
            _DSN_34M,
            *_behind(lon, lat, facing, 3),
            height=None,
            heading=facing,
            scale=12 / 34,
            tip=90,
        )
        for lon, lat, facing in _VERITAS
    ),
    stood=(
        *(
            Stood(year, lon, lat, across=13, height=13)
            for year in (2025, 2023, 2021)
            for lon, lat, _ in _VERITAS
        ),
        # In the lidar, these are no trees: the stands for the cameras of VERITAS, the
        # huts beside them and a trailer, a tank and a generator behind the MMT, a
        # telescope that stays in the photo, a roof that was rolled off, and tanks that
        # the map lacks.
        Stood(2020, -110.952011, 31.675599, across=19, height=9),
        Stood(2020, -110.952721, 31.675162, across=17, height=9),
        Stood(2020, -110.951968, 31.674609, across=17, height=9),
        Stood(2020, -110.951888, 31.674625, across=10, height=9),
        Stood(2020, -110.950938, 31.674986, across=15, height=9),
        Stood(2020, -110.952610, 31.674988, across=13, height=6),
        Stood(2020, -110.884588, 31.689161, across=15, height=9),
        Stood(2020, -110.952778, 31.674795, across=14, height=15),
        Stood(2020, -110.878052, 31.684059, across=14, height=5),
        Stood(2020, -110.878208, 31.684665, across=14, height=6),
        Stood(2020, -110.878122, 31.684339, across=5, height=4),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

CANBERRA_DSCC = Structures(
    lidar="ACT2015",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29940, 11410, 29948, 11418),
    flights=(
        Flight(
            2025,
            # Within some days, by the shadows. The catalogue says December.
            day="2025-11-25",
            # Of the rims.
            leans=(
                ("DSS-43", -0.096, -0.031),
                ("DSS-34", -0.078, -0.066),
                ("DSS-35", -0.104, -0.066),
                ("DSS-36", -0.222, -0.079),
                ("DSS-45", -0.191, -0.072),
                ("DSS-46", -0.045, -0.058),
                ("GRTS", -0.07, -0.06),
            ),
            # Those of the dishes. The sun at 16:11 there.
            shadows=((148.981, -35.4, 1.039, -0.097),),
        ),
    ),
    bare=(
        "47441ce0-af26-4a65-b722-676cd41021cc",  # DSS-43
        "dffa6f55-2589-4b7d-9436-c53c5990bba7",  # DSS-34
        "600393cf-41c1-492e-a8b4-8d62b8932c4e",  # DSS-35
        "9519de2d-69c2-437e-ae52-172e1515c4f2",  # DSS-36
        "13670514-c873-4d0d-a42a-dab46fe54a76",  # DSS-45
        "4659f6ab-7b4c-44cb-a911-9ad4df127358",  # DSS-46
        "f79632f5-e19a-4380-b810-2f307fe0bf60",  # GRTS
        "60af23e3-79e7-4f1c-9edf-35784b4c04eb",  # grass
    ),
    # Two beside trees.
    moved=(
        ("5e1601fa-82a8-4809-8e36-5a10bcfcf791", 0.7, 1.8),
        ("0b78d4ca-d23f-4cc7-812f-f1199665192f", 0.7, 1.8),
    ),
    # As in the photo: the legs over the dishes say how those are turned that point
    # up, but for a half turn (DSS-43) or a quarter.
    models=(
        Model(_DSN_70M, *_DSS_43[:2], height=None, heading=107, scale=1),
        Model(_DSN_34M, *_DSS_34[:2], height=None, heading=22, scale=1),
        Model(_DSN_34M, *_DSS_35[:2], height=None, heading=280, scale=1, tip=37),
        Model(_DSN_34M, *_DSS_36[:2], height=None, heading=282, scale=1, tip=35),
        Model(_DSN_34M, *_DSS_45[:2], height=None, heading=45, scale=1),
        # On another mount, 8 m higher.
        Model(_DSN_34M, *_DSS_46[:2], height=None, heading=0, scale=26 / 34),
        Model(_DSN_34M, *_GRTS[:2], height=None, heading=0, scale=10 / 34, tip=28),
    ),
    stood=(
        *(
            Stood(2025, lon, lat, across + 2, height)
            for lon, lat, across, height in (_DSS_43, _DSS_34, _DSS_45, _DSS_46, _GRTS)
        ),
        # The two that are tipped to the west, in steps up to their upper edge.
        *(
            Stood(2025, lon + east / _CANBERRA_DEGREE_M, lat, across, height)
            for lon, lat, *_ in (_DSS_35, _DSS_36)
            for east, across, height in ((-5.8, 36, 26), (-2.2, 33, 29), (1.2, 26, 32))
        ),
        # In the lidar, these are no trees.
        *(
            Stood(2015, lon, lat, across + 4, height)
            for lon, lat, across, height in _CANBERRA_DISHES
        ),
        # Nor are the sails that shade the playground.
        Stood(2015, 148.98311, -35.40212, 26, 8),
    ),
    tree_m=40,
    fitted=True,
    hilly=True,
    domes=True,
)

HONEYSUCKLE_CREEK = Structures(
    lidar="ACT2015",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29940, 11427, 29948, 11434),
    flights=(
        Flight(
            2025,
            day="2025-12-15",
            # Of the one hut with lidar.
            leans=(("b1fc8807-f70d-404d-8498-3f63ca27265a", 0.15, -0.1),),
            # Of a boulder and a flagpole. The sun at 10:02 there.
            shadows=((148.977, -35.583, -0.84, -0.08),),
        ),
    ),
    # Boulders and slabs, and three roofs where the map has the wrong shape.
    bare=(
        "0097aed8-797b-4efa-ada1-7428ad770d91",
        "10c244fa-39f8-42af-a512-4bc860a4fb68",
        "11a44a51-f085-428c-9479-4574bec1acf6",
        "1262f8e1-da03-4765-a041-35430f9375d9",
        "1741fd99-fb14-43e7-b40a-21dc45bc1c8c",
        "1a3c10c9-5176-4c26-875a-b429d9e8da61",
        "1b674f00-9558-470b-8082-35f7ec4979f7",
        "23c36ea6-d7ad-45d9-b96a-7df4933ee68b",
        "29ab0fd7-67d4-42fc-9ba0-79b5b7a68263",
        "2ebe2a4f-7b71-4643-b773-082a7d7b00c8",
        "356422aa-0d9e-4035-b998-867a8a3356d7",
        "3864ad76-d53e-4639-a7dc-cc6b87a2ba04",
        "3ba18434-8955-432d-823f-447d5e6ad36a",
        "3cfdfa74-a86b-4e6f-be0c-937384528651",
        "3edab613-88e9-49a0-926d-56d82be974f2",
        "45c0d0e5-a7ff-4a6b-8236-d3a132629828",
        "49dc1af9-af2d-4ae8-8f56-b456df5d7696",
        "4a2efdf7-7961-4c9d-8ac5-a5ce67cc7afb",
        "4f2a988e-3d90-4f1e-9f81-72f37852987d",
        "50174e47-d33b-4ee7-97e2-4387d5702589",
        "5214da7c-16f2-4217-92dd-83d8e5232ed1",
        "55cc9ecb-fc4f-45de-926f-bfda8fcaddbf",
        "5e0a67a3-6205-46e1-b578-790ce329a1a6",
        "66acce0d-2d0c-4cc3-a2f6-13bdb4cb0472",
        "6f98a027-952d-41a9-b3c1-b1957285ac60",
        "70229984-5048-4196-986f-5db54589f54e",
        "7490aa62-cc68-456d-9b29-aa4c777b4c0e",
        "7c7184b0-3b8f-43fe-91b3-b8d606e066c5",
        "82002cb4-7eae-4ad3-9a38-6281a47da616",
        "8688013b-4dbc-45f6-b079-7bfb445fbf20",
        "8b20261a-95a1-4db1-9652-63089908c24f",
        "909fdf02-2d1a-4a35-99b5-577bd3174f68",
        "91d12ced-da8d-4f6a-bce5-e291705df9bb",
        "9640de73-c4e5-4b4e-a523-876785c3da90",
        "974f391c-4bc8-4825-bd0d-ff4818581f1f",
        "97a8b269-fd1f-4551-9ea0-2a68d265b428",
        "9d8d32bd-f951-4a19-9ec2-daf67b2a131d",
        "aace9ad1-238e-45c9-a99c-a0d1b3cf1356",
        "ab98d9ee-1625-4c2e-9538-fb4f45a60b6b",
        "b582e5ca-64b0-419f-bc28-a15d41963336",
        "bbbe6d4c-4f49-45d7-b5a5-b8a495a85007",
        "bdcd3359-dbbb-4335-be9e-6dcd9315e752",
        "bf0bb9ff-663b-45da-9507-dbe7a38cb270",
        "c374c5e6-f431-4f17-856b-7f384511be01",
        "c6466eb5-0717-469b-9376-7b592aeca6f0",
        "cbc8356b-d32d-4269-af4f-eb5667a7fcd8",
        "d14f9919-97a0-45c4-a3ce-a0f043d82ec6",
        "d59c523d-19f4-4f49-b06b-dccfc76c1b07",
        "d7c041f1-224d-46aa-b4ff-401bafc34728",
        "dcf31eef-4bad-408c-b28d-54706293ca9b",
        "df6fad39-d007-4221-85c1-00af4ddcce5f",
        "e13d0fd5-8c3f-47ae-8f2f-ee545afda604",
        "e281fd0e-c306-4fce-8cfb-f910dcd70404",
        "e5c8fe4c-e4bf-4540-b6cf-22940f826237",
        "e8994aa5-3a25-4520-bf8e-8d7356da452e",
        "ea11b506-62f9-41b2-bfde-79149f256e48",
        "eddc5e88-1701-4430-ac7f-0436548a568a",
        "f1742812-437b-47d2-9e70-abd37d2aa399",
        "f54cb855-db34-435f-b645-521e3f5ef06d",
        "fce492c4-2c6b-4958-8c6d-7538b1909fa4",
        "fd7bf23e-c525-4bf6-8353-f781bdf57380",
        "ff07a5ec-e3a7-41ed-9d62-4cf46fcdadc9",
    ),
    tree_m=46,
    fitted=True,
    hilly=True,
    domes=True,
)

MOUNT_STROMLO = Structures(
    lidar="ACT2015",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29942, 11403, 29950, 11410),
    # The sun is where it was a quarter of an hour before the photo of Canberra.
    flights=(Flight(2025, day="2025-11-25"),),
    # Without a roof since the fire of 2003, or gone.
    bare=(
        "640a6efd-5ea9-4ad3-b65d-aea5e920efa5",  # the Yale-Columbia refractor
        "26441d45-8fb4-48f6-b048-8216c0e785c8",  # the Great Melbourne
        "47c1cb9d-1df7-4924-8992-06097bcc5be0",  # the workshop
        "18edd4d5-3444-45f0-94e0-844dc1039f0d",  # the MSATT, now a garden
    ),
    moved=(
        # The laser ranging, mapped as one with the roofs at its foot.
        ("2e27f9b0-b310-46f7-9a6d-91d0c12ce395", -2.34, 6.56, 9.4),
        # The three of the visitors.
        ("0586af28-1569-4f85-bc6b-ad4a426cea45", 1, 2.7, 4.8),
        ("71e6e5b2-345b-4ab6-b35a-f47f0ea93306", 0.8, 3.1, 4.8),
        ("df7329f2-2e62-4048-adcb-a14de3c0e9e5", 0.3, 3.3, 4.8),
    ),
    annexed=("2e27f9b0-b310-46f7-9a6d-91d0c12ce395",),
    tree_m=34,
    fitted=True,
    hilly=True,
    domes=True,
)

EFFELSBERG = Structures(
    lidar="3dm_nw",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17005, 3589, 17015, 3596),
    flights=(
        Flight(
            2025,
            day="2025-04-03",
            # The sun at 11:57 UTC there, from the shadow of the dish.
            shadows=((6.8836, 50.5248, 0.13, 1),),
        ),
    ),
    bare=(
        "9c37ad5b-9f2d-4cb7-9b38-e378ab6ad364",  # the dish
        "fb2804d7-4818-485b-8678-375ba3415406",  # antennas on the ground
    ),
    # It looks straight up, in the photo and in the lidar. Its axis is that of the
    # wide leg of its feed.
    models=(
        Model(_DSN_34M, 6.883609, 50.524832, height=None, heading=293, scale=100 / 34),
    ),
    stood=(Stood(2025, 6.883609, 50.524832, across=103, height=84, dark=1.1),),
    tree_m=42,
    # Beeches without leaves: roofs are at -0.1.
    alive=-0.06,
    fitted=True,
    hilly=True,
)

STOCKERT = Structures(
    lidar="3dm_nw",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16991, 3585, 17000, 3592),
    flights=(
        Flight(
            2025,
            day="2025-03-21",
            # The sun at 11:40 UTC there, from the shadow of the small dish.
            shadows=((6.722, 50.5694, 0, 1.2),),
        ),
    ),
    # The tower of the 25 m dish, and the neck that carries it.
    cones=(
        Cone(
            "3f89c412-3fc7-4bfa-aaac-a298e9f669dd",
            (6.722002, 50.569448),
            sides=8,
            foot=19,
            top=5.2,
            start=0.5,
            height=14.5,
            turn=24.4,
        ),
        Cone(
            "3f89c412-3fc7-4bfa-aaac-a298e9f669dd",
            (6.722002, 50.569448),
            sides=8,
            foot=5,
            top=5,
            start=14.5,
            height=20.5,
            turn=24.4,
        ),
    ),
    models=(
        # It looks straight up in the photo, 22 m over the ground.
        Model(
            _DSN_34M,
            6.721962,
            50.56947,
            height=444.8,
            heading=311,
            scale=25 / 34,
            alone=True,
        ),
        Model(
            _DSN_34M,
            6.72358,
            50.56928,
            height=None,
            heading=178,
            scale=10 / 34,
            tip=57,
        ),
    ),
    stood=(
        Stood(2025, 6.721962, 50.56947, across=26, height=28),
        # The same in the lidar, where it looks to the south-west.
        Stood(2021, 6.721942, 50.569437, across=28, height=34),
        Stood(2025, 6.72358, 50.56927, across=12, height=11),
    ),
    # It fits already, and the search would take it to the dish.
    moved=(("3f89c412-3fc7-4bfa-aaac-a298e9f669dd", 0, 0),),
    tree_m=30,
    fitted=True,
    hilly=True,
)

TIRA = Structures(
    lidar="3dm_nw",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17028, 3581, 17037, 3588),
    flights=(
        Flight(
            2025,
            day="2025-04-30",
            # The sun at 12:20 UTC there, from the shadow of the radome.
            shadows=((7.1296, 50.6166, 0.27, 0.71),),
        ),
    ),
    bare=("a89020ae-b857-4bb4-92dd-2748a5830613",),  # gone since the lidar
    radomes=(
        Radome(
            "f27ffaf6-e555-4406-b01c-ecaf7046b760",
            (7.129609, 50.616573),
            across=47.3,
            top=53.7,
            roof=11.2,
        ),
    ),
    tree_m=28,
    fitted=True,
    hilly=True,
)

LOWELL_DISCOVERY_TELESCOPE = Structures(
    lidar="AZ_Coconino_B1_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6238, 5026, 6246, 5032),
    flights=(
        Flight(
            2025,
            day="2025-06-14",
            leans=(("9805338b-1557-4512-acac-479adf2cc28f", -0.33, 0),),
            crowns=(
                (-111.452, 0.37),
                (-111.4371, 0.51),
                (-111.4369, -0.5),
                (-111.38, 0.19),
            ),
            # The sun at 14:00 there, from the shadow of the telescope.
            shadows=((-111.4223, 34.7444, 0.4, 0.17),),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=7.5,
            exposures=True,
            east_west=True,
            cost=0.3,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=5.25, cost=0.5),
        Flight(
            2019,
            Seams("AZ_Seamlines2019", _ARIZONA),
            height_km=6.5,
            off_km=-0.4,
            cost=0.7,
        ),
    ),
    # Its enclosure has eight sides.
    cones=(
        Cone(
            "9805338b-1557-4512-acac-479adf2cc28f",
            (-111.422328, 34.744392),
            sides=8,
            foot=21,
            top=8,
            start=17.3,
            height=23.3,
            turn=19.8,
        ),
    ),
    tree_m=35,
    steady=True,
    fitted=True,
    hilly=True,
)

LOWELL = Structures(
    lidar="AZ_Coconino_B1_2019",
    area=None,
    # The photo and two blocks on each side.
    mapped=Box.of_tiles(14, 6215, 4984, 6224, 4991),
    flights=(
        Flight(
            2025,
            day="2025-06-18",
            # Low houses beside the wood north of the town, whose shadows pass for
            # their leans: as the wood does.
            leans=(
                ("9f4c6ffc-017a-4b32-bfd1-689254ee0d55", -0.33, 0),
                ("f177005c-16aa-4288-bcbd-3fc21d55379b", -0.33, 0),
                ("8bc5eb24-1b46-443d-b0f4-53cc0e74dcab", -0.33, 0),
                ("794991d1-57da-4f83-b4b3-7f8f170e03ac", -0.33, 0),
                ("b47b5287-e304-423b-9ea8-b79b22f20fc7", -0.33, 0),
            ),
            # West of the first streets of the town, and east of Mars Hill.
            split=(
                (-111.66457, 35.195),
                (-111.6631, 35.2005),
                (-111.6628, 35.203),
                (-111.6612, 35.207),
                (-111.662, 35.209),
                (-111.66, 35.213),
            ),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=8,
            exposures=True,
            east_west=True,
            cost=0.3,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=5.25, cost=0.5),
        Flight(
            2019,
            Seams("AZ_Seamlines2019", _ARIZONA),
            height_km=6.5,
            off_km=-0.4,
            cost=0.7,
        ),
    ),
    # The Clark and the Pluto telescope, round and with low roofs.
    cones=(
        Cone(
            "41c72028-823f-4b2f-ae37-ad40ca51049e",
            (-111.664017, 35.202323),
            sides=24,
            foot=13,
            top=1,
            start=10.4,
            height=12.8,
        ),
        Cone(
            "b9674c51-10a4-428a-942b-5664494bb488",
            (-111.665740, 35.203923),
            sides=24,
            foot=6.9,
            top=0.5,
            start=7.8,
            height=9,
        ),
    ),
    # A tank that the map has twice.
    bare=("20dc5e86-cd4d-41d5-bbf0-304697adccc9",),
    # To where the lidar has the domes, and the photo the Discovery Center.
    moved=(
        ("fb155bfd-b2a0-414c-a853-95617b188514", 0.8, -1.1, 10.9),
        ("d6eb8532-a93c-4dbc-821a-e47bd41d3baa", 1, 0.4, 11.2),
        ("88e617b9-5775-463c-889f-7c82153785c8", 0.8, -0.9, 5.8),
        ("3e80c945-94fe-458b-bc6a-d0f098ab74a3", 2.3, 1.2),
    ),
    unmapped_domes=(("Rotunda dome", -111.664632, 35.202888, 12.5),),
    # The Discovery Center, from its shadow: the lidar is older.
    by_eye=(("3e80c945-94fe-458b-bc6a-d0f098ab74a3", 10.5),),
    # The mausoleum and a hut, whose outlines have crowns alone.
    wooded=(
        Box.over(14, -111.66396, 35.2025, -111.66388, 35.20256),
        Box.over(14, -111.66634, 35.20325, -111.66626, 35.20331),
    ),
    # The trees that made way for the Discovery Center and its car park.
    stood=(
        Stood(2019, -111.666583, 35.202616, across=68, height=30),
        Stood(2019, -111.667348, 35.201960, across=116, height=30),
        Stood(2019, -111.667656, 35.201601, across=32, height=30),
        Stood(2019, -111.667920, 35.201888, across=32, height=30),
        Stood(2019, -111.667524, 35.201403, across=32, height=30),
        Stood(2019, -111.667084, 35.201277, across=32, height=30),
        Stood(2019, -111.666820, 35.201403, across=36, height=30),
        Stood(2019, -111.667590, 35.202427, across=30, height=30),
        Stood(2019, -111.667854, 35.202337, across=26, height=30),
        Stood(2019, -111.667150, 35.202445, across=24, height=30),
        Stood(2019, -111.668073, 35.202212, across=20, height=30),
        Stood(2019, -111.666666, 35.201960, across=14, height=30),
        Stood(2019, -111.666644, 35.201691, across=16, height=30),
        Stood(2019, -111.666600, 35.201421, across=20, height=30),
    ),
    tree_m=33,
    fitted=True,
    hilly=True,
)

ANDERSON_MESA = Structures(
    lidar="AZ_Coconino_B1_2019",
    area=None,
    mapped=Box.of_tiles(14, 6227, 4993, 6235, 5000),
    flights=(
        Flight(
            2025,
            day="2025-06-18",
            crowns=((-111.57, -0.15), (-111.515, 0.5)),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=8,
            exposures=True,
            east_west=True,
            cost=0.3,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=5.25, cost=0.5),
        Flight(
            2019,
            Seams("AZ_Seamlines2019", _ARIZONA),
            height_km=6.5,
            off_km=-0.4,
            cost=0.7,
        ),
    ),
    # The pipes and the arms of NPOI, a metre high.
    bare=(
        "ad6bb992-900c-4ed4-942c-20dba98a2b69",
        "5968fcde-a761-41e1-a6db-85cbfcb08b1c",
    ),
    fitted=True,
    domes=True,
    hilly=True,
)

USNO_FLAGSTAFF = Structures(
    # That of the observatory first. The other has the houses in the east.
    lidar="USGS_LPC_AZ_VerdeKaibab_B1_2018_LAS_2019",
    older_lidar="AZ_Coconino_B1_2019",
    area=None,
    mapped=Box.of_tiles(14, 6209, 4985, 6217, 4992),
    flights=(
        Flight(
            2025,
            day="2025-06-18",
            # As the Strand dome leans.
            leans=(
                ("Strand dome", 0.38, -0.05),
                ("d28f01c9-d9cf-4d51-a009-0280a61c2dec", 0.38, -0.05),
                ("6d3546fc-b39e-4200-bd82-d56e35a7f29e", 0.38, -0.05),
            ),
            # A seam is at -111.729.
            crowns=(
                (-111.763, 0.1),
                (-111.7291, 0.52),
                (-111.7289, -0.47),
                (-111.71, -0.24),
            ),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=8,
            exposures=True,
            east_west=True,
            cost=0.3,
        ),
        Flight(2021, Seams("Seamlines_AZ4_2021", _ARIZONA), height_km=5.25, cost=0.5),
        Flight(
            2019,
            Seams("AZ_Seamlines2019", _ARIZONA),
            height_km=6.5,
            off_km=-0.4,
            cost=0.7,
        ),
    ),
    # Newer than the lidar: its size is that of the photo.
    radomes=(
        Radome(
            "682c4fa0-636d-47bb-a1f5-220f130a40fd",
            (-111.738376, 35.184367),
            across=9,
            top=8,
            roof=3.5,
        ),
    ),
    unmapped_domes=(
        ("Strand dome", -111.740636, 35.184056, 20),
        ("East dome", -111.738223, 35.18436, 7.1),
    ),
    fitted=True,
    hilly=True,
)

MOUNT_LEMMON = Structures(
    lidar="AZ_PimaCo_2_2021",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6295, 5235, 6308, 5244),
    flights=(
        Flight(
            2025,
            day="2025-07-26",
            leans=(
                ("4f7d593b-6e91-435e-a5e6-181983468ecf", 0.75, 0.04),
                ("dbe02825-808a-4ca5-91e3-e4e568d06a60", 0.76, 0.04),
            ),
            crowns=(
                (-110.8275, 0.02),
                (-110.8041, 0.33),
                (-110.8039, -0.58),
                (-110.7256, 0.59),
                (-110.7254, -0.46),
                (-110.7, -0.05),
            ),
        ),
        Flight(
            2023,
            Seams("2023_Arizona_Image_Dates", _ARIZONA),
            height_km=8.5,
            exposures=True,
            east_west=True,
            cost=0.3,
        ),
        Flight(
            2021,
            Seams("Seamlines_AZ4_2021", _ARIZONA),
            height_km=6,
            off_km=-0.2,
            cost=0.5,
        ),
        # As its domes lean on both mountains.
        Flight(
            2019,
            Seams("AZ_Seamlines2019", _ARIZONA),
            height_km=1.75,
            off_km=0.55,
            cost=0.7,
        ),
    ),
    # The domes where the lidar has them: those around Mount Bigelow, then those of
    # the summit, the 1.5 metre and the radar first.
    moved=(
        ("4f7d593b-6e91-435e-a5e6-181983468ecf", 4.6, -1.7, 13.5),
        ("dbe02825-808a-4ca5-91e3-e4e568d06a60", 2.7, 0.2, 7.5),
        ("bd4ed29e-ffaa-442e-95be-c04c86e6ecfc", 0.9, -2.5, 12),
        ("423536ce-c1b5-4789-abe3-5eeb1af68fd5", 1.7, -0.3, 10.7),
        ("4dd24c01-6af6-4084-9e2d-6391ddcedd0c", 1.3, -0.4, 7.4),
        ("61ce1abb-6a98-4b96-a28e-f155357fa908", 0.7, -0.3, 10),
        ("8f1eb2fb-bbeb-42fb-9c08-110f3617933c", 0, 0, 3.6),
        ("93fb229e-f352-42dc-ae80-be3e139cd6c4", 1.2, -1.2, 8.4),
        ("f57b0e8c-6c05-404a-9612-9c8ea83cd108", 1.4, -0.5, 6.8),
        ("f710d7b6-6b43-416a-8ba7-dfd420d9f02a", 1.6, -0.8, 6.2),
        ("61333685-fb3f-47e8-90db-ce101219a418", 1, 0, 6.9),
    ),
    annexed=(
        "bd4ed29e-ffaa-442e-95be-c04c86e6ecfc",
        "423536ce-c1b5-4789-abe3-5eeb1af68fd5",
    ),
    unmapped_domes=(("Dome of OWL-4", -110.789300, 32.442175, 3.7),),
    tree_m=40,
    fitted=True,
    hilly=True,
    # A tree that was felled after the lidar.
    stood=(Stood(2021, -110.788784, 32.442513, across=8, height=8),),
)

DAVID_DUNLAP = Structures(
    lidar="GTA_2023",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 9150, 4196, 9159, 4202),
    flights=(
        Flight(
            2023,
            # The index of Ontario has frames of this day and of 14 May there. How the
            # great dome leans and the way of its shadow fit those of this day.
            day="2023-04-27",
            leans=(
                ("f0fba9b2-9e4b-407c-8834-f234df417cec", -0.1, 0.12),
                ("2fff48a4-9522-410d-85c2-543fbca1775b", -0.1, 0.12),
            ),
        ),
    ),
    # The great dome, where the lidar has it, in a ring that is as high as its wall.
    moved=(("f0fba9b2-9e4b-407c-8834-f234df417cec", -0.5, 1.2, 18.6),),
    annexed=("f0fba9b2-9e4b-407c-8834-f234df417cec",),
    # Those on the offices.
    unmapped_domes=(
        ("North dome", -79.422391, 43.862491, 7.6),
        ("Middle dome", -79.422439, 43.862367, 8.2),
        ("South dome", -79.422391, 43.862245, 7.6),
    ),
    tree_m=34,
    fitted=True,
)

# The domes of the 1.6 m telescope and of the public observatory. Each stands in the
# middle of a wider base: a round one and one with eight sides.
_OMM, _ASTROLAB = (-71.152671, 45.455758), (-71.149271, 45.455665)

MONT_MEGANTIC = Structures(
    lidar="hrdem_GrandMtl",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 9903, 4051, 9912, 4057),
    flights=(
        Flight(
            2023,
            # That of the whole sheet which begins 200 m south of the dome. Its own
            # sheet has 8 and 9 May too.
            day="2023-05-06",
            # From the domes of the lidar to those of the photo.
            leans=(
                ("901e26ca-c836-4e86-9c30-5011a430a463", -0.07, 0.11),
                ("2c04c82d-b5b0-4b10-9675-30117bd966b3", -0.07, 0.11),
            ),
            # That of the dome. The sun at 8:35 there.
            shadows=((-71.1527, 45.4558, -1.61, 0.24),),
        ),
    ),
    moved=(
        ("901e26ca-c836-4e86-9c30-5011a430a463", 0, 0, 13.2),
        ("2c04c82d-b5b0-4b10-9675-30117bd966b3", 0, 0, 6.6),
    ),
    traced=(
        (
            "901e26ca-c836-4e86-9c30-5011a430a463",
            tuple(_behind(*_OMM, turn, 9.5) for turn in range(0, 360, 15)),
        ),
        (
            "2c04c82d-b5b0-4b10-9675-30117bd966b3",
            tuple(_behind(*_ASTROLAB, turn + 22.5, 5.8) for turn in range(0, 360, 45)),
        ),
    ),
    annexed=(
        "901e26ca-c836-4e86-9c30-5011a430a463",
        "2c04c82d-b5b0-4b10-9675-30117bd966b3",
    ),
    # The wires of a power line, which the surface model has as a wall.
    stood=tuple(
        Stood(2018, -71.15039 + step * 6.34e-5, 45.455838 + step * 6.2e-6, 6, 12)
        for step in range(22)
    ),
    tree_m=32,
    fitted=True,
    hilly=True,
    domes=True,
)

SNOLAB = Structures(
    lidar="ON_Sudbury_UTM17_2023",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 8989, 3958, 8998, 3965),
    flights=(Flight(2021, day="2021-05-19"),),
    bare=(
        # Pulled down before the photo.
        "cf4f82f0-bfcd-4438-9a76-4d42a4cef041",
        # A shed that was gone when the lidar was flown.
        "f6899294-f9cf-4ea6-8300-0ea9ba512b1e",
    ),
    traced=(
        # The surface building of SNOLAB with its halls, less one from after the photo.
        (
            "e1e909aa-acd2-41f5-a66f-0f87201e1139",
            (
                (-81.186752, 46.471550),
                (-81.186913, 46.471499),
                (-81.187039, 46.471614),
                (-81.186809, 46.471735),
                (-81.187049, 46.471966),
                (-81.186908, 46.472035),
                (-81.186919, 46.472067),
                (-81.186825, 46.472110),
                (-81.186736, 46.472110),
                (-81.186621, 46.471984),
                (-81.186548, 46.472045),
                (-81.186470, 46.471970),
                (-81.186423, 46.471988),
                (-81.186303, 46.471776),
                (-81.186611, 46.471625),
            ),
        ),
        # The works under the other headframe, which the map has too far south.
        (
            "3e41b992-f77c-48e4-95d8-5252bd41db52",
            (
                (-81.175280, 46.463052),
                (-81.175614, 46.463207),
                (-81.175723, 46.463160),
                (-81.176016, 46.463304),
                (-81.175901, 46.463361),
                (-81.175885, 46.463512),
                (-81.176063, 46.463580),
                (-81.176136, 46.463544),
                (-81.176193, 46.463591),
                (-81.175932, 46.463857),
                (-81.175734, 46.463799),
                (-81.175270, 46.464299),
                (-81.175066, 46.464213),
                (-81.174920, 46.464349),
                (-81.174492, 46.464144),
                (-81.174910, 46.463720),
                (-81.174904, 46.463667),
                (-81.175139, 46.463519),
                (-81.175228, 46.463419),
                (-81.175024, 46.463307),
                (-81.175061, 46.463221),
            ),
        ),
        # A hall that the map has too short.
        (
            "84fdeba5-f1de-48db-a36b-301c6a1b91d9",
            (
                (-81.190065, 46.466130),
                (-81.190337, 46.466252),
                (-81.190023, 46.466622),
                (-81.190170, 46.466690),
                (-81.190023, 46.466838),
                (-81.189596, 46.466655),
            ),
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
    narrow=True,
)

ALGONQUIN = Structures(
    lidar="fri_spl-2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 9273, 4005, 9282, 4012),
    flights=(
        Flight(
            2015,
            # That of its strips in the index of Ontario.
            day="2015-05-06",
            # Of the rim of the dish, then as far as the offices are from there to
            # the middle of the strip, which goes east and west.
            leans=(
                ("2cd75bda-4dc4-495c-a4d3-71d60358c95e", 0, -0.25),
                ("36404646-af13-4b00-bbbb-d1e580a42032", 0, -0.25),
                ("4f2e6cf0-7c1b-4c07-9a08-312bc9e2a0ec", 0, -0.25),
                ("62ac09f8-4126-4f0a-b222-c0db1a7299dc", 0, -0.25),
                ("12bb6fd9-c835-4cdb-a72f-6e3e32b2bc52", 0, -0.17),
                ("29bd57ec-ea14-423e-a7f2-a9c6c3a02e30", 0, -0.17),
                ("5120acef-181c-4440-9e21-7ed903536891", 0, -0.17),
                ("c2f03655-ff96-48f1-a08b-6ffab3d6cf9f", 0, -0.17),
                ("f8125aa3-f1e6-4506-a2ce-cd045ab8f805", 0, -0.17),
            ),
            # That of the dish. The sun at 11:11 there.
            shadows=((*_ARO, -0.6, 0.515),),
        ),
    ),
    # DSN's 70 m antenna stands in for it, with the axes at the same height.
    models=(
        Model(
            _DSN_70M,
            *_ARO,
            height=None,
            heading=_ARO_FACING - 90,
            scale=46 / 70,
            tip=64,
        ),
    ),
    stood=(
        # Its mount, its receivers, and the dish in rows from its upper edge down.
        Stood(2015, *_ARO, across=17, height=28),
        Stood(2015, *_behind(*_ARO, _ARO_FACING, -22), across=6, height=35),
        *(
            Stood(
                2015,
                *_behind(*_behind(*_ARO, _ARO_FACING, -ahead), _ARO_FACING - 90, side),
                across=8,
                height=height,
            )
            for ahead, half, height in (
                (4, 12, 46),
                (8, 18, 38),
                (12, 18, 30),
                (16, 18, 22),
                (20, 12, 14),
            )
            for side in range(-half, half + 1, 6)
        ),
        # In the lidar, these are no trees: it faces 82 degrees there. Then two
        # smaller dishes, one of which stays in the photo, and a third.
        Stood(2019, *_behind(*_ARO, 82, -8), across=52, height=48),
        Stood(2019, -78.070276, 45.955575, across=14, height=8),
        Stood(2019, -78.070133, 45.955568, across=13, height=16),
        Stood(2019, -78.070456, 45.955563, across=9, height=7),
    ),
    tree_m=42,
    fitted=True,
    hilly=True,
    domes=True,
)

GORNERGRAT = Structures(
    lidar="swisssurface3d-2021",
    older_lidar="swisssurface3d-2022",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17087, 4003, 17096, 4009),
    flights=(
        Flight(
            2023,
            day="2023-09-07",
            leans=(("b1dad9da-b31e-4793-b956-fd2f04121047", 0, 0.16),),
            # The sun at 12:38 there, from the shadow of the south dome.
            shadows=((7.7836, 45.9834, -0.28, 0.832),),
        ),
    ),
    # The north dome and the south one.
    moved=(
        ("60adddfa-dba5-4177-b250-c9a3f2fa7b88", 0, 0.4, 8.4),
        ("539df604-6f7b-444e-af16-85bc9ceb9f61", 0, 0, 9.2),
    ),
    # Too high up for trees: what passes for them is rock and ice.
    tree_m=1,
    fitted=True,
    hilly=True,
    joined=True,
)

JUNGFRAUJOCH = Structures(
    lidar="swisssurface3d-2022",
    older_lidar="swisssurface3d-2021",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17106, 3951, 17115, 3958),
    flights=(
        Flight(
            2024,
            day="2023-09-06",
            leans=(("863e98ea-94ff-4774-a081-1493af7e010c", 0.02, 0.16),),
            # The sun at 12:29 there, from the shadow of the Sphinx.
            shadows=((7.985, 46.5475, -0.33, 0.836),),
        ),
    ),
    unmapped_domes=(
        ("Sphinx, east dome", 7.9851255, 46.5475107, 7.5),
        ("Sphinx, middle dome", 7.9849191, 46.5474607, 3.4),
    ),
    # Too high up for trees: what passes for them is rock and ice.
    tree_m=1,
    fitted=True,
    hilly=True,
    joined=True,
)

ZIMMERWALD = Structures(
    lidar="swisssurface3d-2023",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17058, 3921, 17068, 3928),
    flights=(Flight(2024, day="2024-04-13"),),
    moved=(
        ("2eba58a3-02b9-43ae-ac1d-931e42cd47ed", 0, 0, 5.6),
        ("905958d7-6e4f-42d0-b3b9-94f60f4a1adc", 0, 0, 4.4),
    ),
    unmapped_domes=(
        ("West dome of the south house", 7.4650841, 46.8769582, 6.4),
        ("East dome of the south house", 7.4652341, 46.8769602, 2.5),
        ("Dome of the north house", 7.4652201, 46.8772279, 6.2),
    ),
    tree_m=37,
    fitted=True,
    hilly=True,
    joined=True,
)

SAUVERNY = Structures(
    lidar="swisssurface3d-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16937, 3973, 16947, 3980),
    # Nobody says the day: the sun was as high and as far east as on it at 11:08.
    flights=(Flight(2026, day="2026-04-12"),),
    # A frame of beams in the shape of a dome, over red panels.
    towers=(Tower("ea868961-fcc4-4401-b300-f512a9aacc18", height=15, taper=0.75),),
    moved=(("ea868961-fcc4-4401-b300-f512a9aacc18", -0.8, 0.5),),
    # A place to park.
    bare=("89139d1b-c707-4c5e-8791-ea5088b766e9",),
    unmapped_domes=(
        ("Dome in the clearing", 6.1349691, 46.3091677, 7),
        ("Dome of Astrotech", 6.1334618, 46.3087527, 7),
    ),
    tree_m=34,
    fitted=True,
    hilly=True,
    joined=True,
)

ROQUE_DE_LOS_MUCHACHOS = Structures(
    lidar="PNOA-2023-CANAR",
    saved=(
        "PNOA_2023_CANAR_217-3185_H28_NPC02.laz",
        "PNOA_2023_CANAR_217-3186_H28_NPC02.laz",
        "PNOA_2023_CANAR_218-3185_H28_NPC02.laz",
        "PNOA_2023_CANAR_218-3186_H28_NPC02.laz",
        "PNOA_2023_CANAR_219-3185_H28_NPC02.laz",
        "PNOA_2023_CANAR_219-3186_H28_NPC02.laz",
    ),
    area=(Box.of_tiles(14, 14755, 5573, 14757, 5574),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 14751, 5570, 14760, 5578),
    # Its mosaic is of May, from several strips, so neighbours can lean to other sides.
    flights=(
        Flight(
            2024,
            day="2024-05-15",
            leans=(
                # From the GTC to the first telescope of 23 m.
                ("4336d92e-c750-4f81-8d8f-340fea9e27f1", 0.2, 0.13),
                ("c72a1ec2-0619-4012-b60e-57f746397597", 0.15, -0.05),
                ("4ac32dd5-7437-4673-a069-a929d356576d", 0.1, -0.03),
                # The fourth, MAGIC and the Galileo telescope.
                ("c772978d-d9fb-4d14-b788-e8525319be2b", -0.23, -0.01),
                ("5a6502ad-1a4b-459d-92e3-dc3b6f24d320", -0.18, -0.1),
                ("ee40bdd5-e897-4328-8bb3-014ee1c508d1", -0.18, 0),
                ("eceeed7b-9f06-4c82-863e-ac9aef029043", -0.2, -0.1),
                ("19828175-3a80-4aa7-8aa7-91bf2aa6991e", -0.16, 0.05),
                # The third, the NOT, the Residencia and the hall beside it.
                ("15867092-2dd4-4d31-b71a-bb6646f120c3", 0.17, 0.08),
                ("f29bc5d6-656d-44ef-aaeb-a5b56b26b9fa", 0.07, 0.03),
                ("d2c9267e-1dab-44e3-98b8-10c06b333c3b", 0.01, 0.06),
                ("a30012b1-5ab5-435a-9f50-6270209c93d2", -0.01, 0.06),
                # The Herschel telescope and all to the east of it.
                ("db55c44b-11a2-4ad2-b13e-d1a6a44eda66", 0.32, 0.04),
                ("8dfee016-8db5-4a1e-b26f-d8250ad183e6", 0.25, 0),
                ("53e70da0-c44c-4523-8ba6-726cf06b912a", 0.24, -0.03),
                ("7c585a55-14d7-475a-8eeb-d7b856541ebf", 0.3, 0),
                ("a1f3fe14-600e-4950-b0df-aa70c681fc28", 0.3, -0.05),
                ("c456d98b-f2b4-4496-869c-78b6ae63de1e", 0.4, -0.02),
                ("695b2fff-a10f-4954-97ca-d864195cfc1e", 0.47, 0),
                ("6c71cef8-2433-4fe2-997c-f09e7f6a692f", 0.45, 0.07),
            ),
            # The sun at 13:52 UTC on that day, from the shadows of the NOT, the Dutch
            # Open Telescope and Mercator.
            shadows=((-17.885, 28.7585, 0.19, 0.165),),
        ),
    ),
    # An open tower with a round cover on it: the Dutch Open Telescope.
    water_towers=(
        WaterTower(
            "Dutch Open Telescope",
            height=18.7,
            place=(-17.8813342, 28.7596422),
            tank=8.5,
        ),
    ),
    bare=(
        # Dishes of mirrors on their rings of rails: four of 23 m, two of 17 m and a
        # small one. The map has the first ones 45 m high.
        "fe93fed9-0a32-4023-b4ee-780026cae5ca",
        "d0114a76-3def-495c-8a69-fe35e313fab9",
        "33f4a0a8-1d3d-4b9b-bfc7-e4273abd56a5",
        "fd0b3a7c-5dcc-4e58-bf03-d247d609b406",
        "874adbe4-72cd-441c-8b6e-dd9173c5bf04",
        "76bdd17d-49aa-4cbf-9e46-93f55484a863",
        "a21efe7d-899e-4906-abd6-20d343eceed4",
        # The Dutch Open Telescope again.
        "7c585a55-14d7-475a-8eeb-d7b856541ebf",
        # The platform of two domes.
        "c65e86be-d445-4a75-a162-165a329122b2",
        # Slabs, and ground where the lidar and the photo have nothing.
        "5ac7a1ac-4a05-4793-b5cf-e16bbdb4bfd5",
        "4675224d-795c-4bd7-879e-474f0b906dc4",
        "224dd3ee-60a4-4609-b99d-2f75ffaadfa4",
        "82de10de-021f-4ffb-91d8-81d924950f88",
        "bcec4c2e-ee5f-41ab-b04a-ead978e6c607",
        "951718d4-02e0-4c5a-8bdd-643ebc86e94c",
        "753b41c7-748b-44a7-b9f7-54978d66fb0b",
        "15fba986-3cb6-4205-b78f-1d7a4dadc7ba",
        "d2f6d276-aee6-48d3-aa2a-a17d438cebbe",
        "030f833d-9dae-48a6-91c9-7e59030d44e7",
        "84468c22-0277-43e1-af37-77fe7c3fc235",
        # The Swedish telescope of 60 cm, gone since the lidar.
        "535757d3-279d-46af-9bf6-a238ad20d8fc",
        "872fa87d-669a-4236-aa80-391e0971e96f",
    ),
    stood=(
        # In the lidar, these are no trees: the dishes of MAGIC and the first of 23 m,
        # each with the arm that holds its camera.
        Stood(2023, -17.8900641, 28.7619569, 25, 21),
        Stood(2023, -17.8900846, 28.7620827, 10, 21),
        Stood(2023, -17.8905568, 28.7613122, 25, 21),
        Stood(2023, -17.8905568, 28.7614272, 11, 21),
        Stood(2023, -17.8915000, 28.7615198, 34, 31),
        Stood(2023, -17.8915000, 28.7616797, 20, 31),
    ),
    moved=(
        # The domes of the GTC, Herschel, Newton, the NOT, Mercator, a seeing monitor,
        # SuperWASP-Qatar, GOTO and the counting house of MAGIC.
        ("4336d92e-c750-4f81-8d8f-340fea9e27f1", 4.8, -1.1, 35),
        ("db55c44b-11a2-4ad2-b13e-d1a6a44eda66", -0.2, -1.6, 28),
        ("6c71cef8-2433-4fe2-997c-f09e7f6a692f", 3.4, -0.2, 19.4),
        ("f29bc5d6-656d-44ef-aaeb-a5b56b26b9fa", 0, -0.5, 12.8),
        ("c456d98b-f2b4-4496-869c-78b6ae63de1e", -1.6, -0.1, 8.5),
        ("41da720c-3722-4b4d-be4a-b92d9e8972f6", -0.1, -0.8, 4.8),
        ("d829504a-185c-4e20-ba64-e0be6a99657b", -0.4, -0.8, 6),
        ("0e6adf5a-e36b-433e-8322-29aebb581470", 0, 0, 6.6),
        ("5bce7688-80f9-40c4-88ee-ca40b2a01210", 0, 0, 6.6),
        ("ac1e5503-0d64-4ebc-bfd8-b87a65fb55f0", 3.6, 4.0, 4.4),
    ),
    traced=(
        # The towers to the cameras of MAGIC and of the telescopes of 23 m: the map has
        # their fences.
        (
            "5a6502ad-1a4b-459d-92e3-dc3b6f24d320",
            (
                (-17.8901348, 28.7621574),
                (-17.8900784, 28.7621583),
                (-17.8900753, 28.7621071),
                (-17.8901307, 28.7621071),
            ),
        ),
        (
            "ee40bdd5-e897-4328-8bb3-014ee1c508d1",
            (
                (-17.8905772, 28.7615280),
                (-17.8905249, 28.7615280),
                (-17.8905249, 28.7614759),
                (-17.8905772, 28.7614759),
            ),
        ),
        (
            "c72a1ec2-0619-4012-b60e-57f746397597",
            (
                (-17.8915538, 28.7618204),
                (-17.8914636, 28.7618204),
                (-17.8914636, 28.7617458),
                (-17.8915538, 28.7617458),
            ),
        ),
        (
            "c772978d-d9fb-4d14-b788-e8525319be2b",
            (
                (-17.8914334, 28.7627361),
                (-17.8913432, 28.7627361),
                (-17.8913432, 28.7626615),
                (-17.8914334, 28.7626615),
            ),
        ),
        (
            "15867092-2dd4-4d31-b71a-bb6646f120c3",
            (
                (-17.8926004, 28.7631368),
                (-17.8925102, 28.7631368),
                (-17.8925102, 28.7630622),
                (-17.8926004, 28.7630622),
            ),
        ),
        (
            "4ac32dd5-7437-4673-a069-a929d356576d",
            (
                (-17.8927448, 28.7621534),
                (-17.8926546, 28.7621534),
                (-17.8926546, 28.7620788),
                (-17.8927448, 28.7620788),
            ),
        ),
        # The hall of the GTC, up to its dome.
        (
            "b30aa70e-25c5-4522-bdd9-9a6fa21d7ce5",
            (
                (-17.8921238, 28.7564747),
                (-17.8921165, 28.7564803),
                (-17.8920986, 28.7564598),
                (-17.8920589, 28.7564331),
                (-17.8920127, 28.7564163),
                (-17.8919631, 28.7564106),
                (-17.8919135, 28.7564163),
                (-17.8918673, 28.7564331),
                (-17.8918276, 28.7564598),
                (-17.8917972, 28.7564946),
                (-17.8917780, 28.7565351),
                (-17.8917715, 28.7565786),
                (-17.8917761, 28.7566095),
                (-17.8916320, 28.7562908),
                (-17.8916352, 28.7562620),
                (-17.8916910, 28.7562448),
                (-17.8919612, 28.7561470),
            ),
        ),
        # The control building of the Galileo telescope, up to the bridge to its door.
        (
            "0d8e30a9-59f0-4bc2-a59f-65567a876a0f",
            (
                (-17.8889813, 28.7541448),
                (-17.8889626, 28.7541495),
                (-17.8887255, 28.7540911),
                (-17.8887895, 28.7538996),
                (-17.8888667, 28.7539112),
                (-17.8889653, 28.7540093),
                (-17.8889573, 28.7540327),
                (-17.8889536, 28.7541191),
            ),
        ),
        # The Swedish Solar Telescope: its tower, and the roof at its foot.
        (
            "53e70da0-c44c-4523-8ba6-726cf06b912a",
            (
                (-17.8807039, 28.7597261),
                (-17.8807561, 28.7596784),
                (-17.8808094, 28.7597225),
                (-17.8807561, 28.7597701),
            ),
        ),
        (
            "e4cd1f85-e7a6-4994-afba-2ac06c2c9dc5",
            (
                (-17.8807821, 28.7596851),
                (-17.8807557, 28.7596633),
                (-17.8806865, 28.7597264),
                (-17.8807104, 28.7597465),
                (-17.8807061, 28.7597502),
                (-17.8805743, 28.7596305),
                (-17.8806631, 28.7595452),
                (-17.8807920, 28.7596766),
            ),
        ),
    ),
    # The tower to the cameras of the second telescope of 23 m, half built in the
    # lidar, as high as that of the first.
    heights=(("4ac32dd5-7437-4673-a069-a929d356576d", 13.5),),
    mistaken=(
        "e4cd1f85-e7a6-4994-afba-2ac06c2c9dc5",
        "847e9d92-f4f9-4ea4-92e9-a58afd7b1dc8",
        "0d8e30a9-59f0-4bc2-a59f-65567a876a0f",
    ),
    # Pines on the slope to the north.
    tree_m=36,
    fitted=True,
    hilly=True,
    domes=True,
)

TEIDE = Structures(
    lidar="PNOA-2023-CANAR",
    saved=(
        "PNOA_2023_CANAR_351-3132_H28_NPC02.laz",
        "PNOA_2023_CANAR_352-3132_H28_NPC02.laz",
    ),
    area=(Box.of_tiles(14, 14880, 5615, 14881, 5616),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 14877, 5612, 14885, 5619),
    flights=(
        Flight(
            2024,
            # Its mosaic is of March: on this day the sun at 13:45 has the shadows of the
            # solar towers.
            day="2024-03-11",
            leans=(
                ("4ce86f10-cb37-4c6f-92c6-559767154867", 0.05, 0.32),
                ("65f44c30-0cb1-4113-8abf-1b7d81b70eef", 0, 0.31),
                ("ae53fe7b-b399-4ea2-a7b4-aa189cf3d244", -0.02, 0.29),
                ("35ef5e0f-698d-4e2c-838a-eb0f7e2e8465", -0.09, 0.28),
                ("4b940b0c-6a2a-46db-8b25-3beb1bad814a", -0.13, 0.32),
            ),
            shadows=((-16.5107, 28.3018, 0.15, 0.62),),
        ),
    ),
    bare=(
        # Ground where the lidar and the photo have nothing: one is the SONG telescope,
        # 2.5 m high in the map.
        "36520538-1da3-4044-9550-a573b5faf216",
        "fa019602-9694-4e05-aaf4-29643fa2db71",
        "c9f0d52c-fee8-41e3-80da-9135fc0a4ce6",
        "017ac89a-2c2d-494a-bfdc-85fef6bbea99",
        "274612f0-3388-433c-9998-62c5a8095473",
    ),
    unmapped_domes=(
        ("Two domes in the south-east, west", -16.5095658, 28.2987106, 5.4),
        ("Two domes in the south-east, east", -16.5094815, 28.2987128, 5.3),
        ("Dome east of the IAC-80", -16.5106145, 28.2995955, 5),
        ("Dome north of the Laboratorio Solar", -16.5115622, 28.2999995, 6.8),
        ("Dome west of the Carlos Sánchez", -16.5116386, 28.3004334, 6.2),
        ("Dome in the east", -16.5081694, 28.2997215, 4.2),
    ),
    traced=(
        # The map has a half of each.
        (
            "02e2a99a-33e2-40e1-bfd8-796b4a0956d7",
            (
                (-16.5113509, 28.3006116),
                (-16.5112488, 28.3006749),
                (-16.5111951, 28.3006002),
                (-16.5112990, 28.3005369),
            ),
        ),
        (
            "4155108b-978f-4f6f-a0fe-45d4d8d355af",
            (
                (-16.5087863, 28.3027299),
                (-16.5086814, 28.3027161),
                (-16.5086929, 28.3026447),
                (-16.5087944, 28.3026554),
            ),
        ),
    ),
    # Nothing but shrubs grows there.
    tree_m=4,
    fitted=True,
    hilly=True,
    domes=True,
)

BIG_BEAR = Structures(
    lidar="USGS_LPC_CA_SoCal_Wildfires_B1_2018_LAS_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5737, 5070, 5745, 5077),
    flights=(
        Flight(2024, Seams("2024_California_Image_Dates", _CALIFORNIA), height_km=2.4),
        Flight(
            2022, Seams("Seamlines_ca06_2022", _CALIFORNIA), height_km=2.5, cost=0.3
        ),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=3.8,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=5.0,
            cost=0.6,
        ),
    ),
    radomes=(
        # The dome of the Goode Solar Telescope, by the lidar.
        Radome(
            "2b4ffc8e-a3fa-4987-8f9f-090b9ee86e8f",
            (-116.921258, 34.258355),
            across=10.7,
            top=20.6,
            roof=10.9,
            wall=4.4,
        ),
    ),
    # The small dome on the causeway.
    moved=(("9c758c29-2367-4ef6-9769-a56c902fd9e9", 0.2, -0.1, 3.7),),
    unmapped_buildings=(
        (
            "South annex of the Goode Solar Telescope",
            (
                (-116.921276, 34.258312),
                (-116.921241, 34.258312),
                (-116.921241, 34.258282),
                (-116.921276, 34.258282),
            ),
        ),
    ),
    traced=(
        # The Goode Solar Telescope.
        (
            "2b4ffc8e-a3fa-4987-8f9f-090b9ee86e8f",
            (
                (-116.921200, 34.258401),
                (-116.921200, 34.258309),
                (-116.921314, 34.258309),
                (-116.921314, 34.258401),
            ),
        ),
    ),
    tree_m=42,
    fitted=True,
    hilly=True,
)

MAGDALENA_RIDGE = Structures(
    lidar="NM_SouthCentral_B9_2018",
    older_lidar="NM_NRCS_MiddleRioGrande_2017",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6623, 5095, 6632, 5102),
    flights=(
        Flight(2024, Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO), height_km=5.4),
        Flight(
            2022, Seams("Seamlines_NM35_2022", _NEW_MEXICO), height_km=4.6, cost=0.3
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=3.9,
            cost=0.5,
        ),
        Flight(
            2018, Seams("NewMexico2018Seamlines", _NEW_MEXICO), height_km=6, cost=0.6
        ),
    ),
    unmapped_domes=(
        ("Dome of the 2.4-metre telescope", -107.1893458, 33.9848661, 11.4),
        ("Unit telescope of the interferometer", -107.1870599, 33.9783822, 8.1),
        ("Dome of the Langmuir Laboratory", -107.1812872, 33.9752783, 6.9),
    ),
    unmapped_buildings=(
        (
            "Langmuir Laboratory",
            (
                (-107.181316, 33.975454),
                (-107.181192, 33.975454),
                (-107.181193, 33.975276),
                (-107.181206, 33.975237),
                (-107.181240, 33.975209),
                (-107.181286, 33.975199),
                (-107.181333, 33.975209),
                (-107.181367, 33.975237),
                (-107.181380, 33.975276),
                (-107.181367, 33.975315),
                (-107.181316, 33.975350),
            ),
        ),
        (
            "East building of the Langmuir Laboratory",
            (
                (-107.181113, 33.975360),
                (-107.180921, 33.975360),
                (-107.180921, 33.975240),
                (-107.181020, 33.975240),
                (-107.181020, 33.975279),
                (-107.181113, 33.975279),
            ),
        ),
    ),
    traced=(
        # The interferometer, 18 m from where the map has it.
        (
            "40e1ac6d-41cd-4c4b-b29b-a426af813f80",
            (
                (-107.186659, 33.978393),
                (-107.186698, 33.978274),
                (-107.186464, 33.978228),
                (-107.186462, 33.978252),
                (-107.184569, 33.977895),
                (-107.184554, 33.977973),
                (-107.186014, 33.978255),
                (-107.185999, 33.978296),
                (-107.186086, 33.978311),
                (-107.186099, 33.978272),
                (-107.186426, 33.978337),
                (-107.186427, 33.978369),
                (-107.186252, 33.978531),
                (-107.186320, 33.978587),
                (-107.186203, 33.978668),
                (-107.186269, 33.978721),
                (-107.186347, 33.978680),
                (-107.186357, 33.978693),
                (-107.186521, 33.978547),
                (-107.186496, 33.978524),
                (-107.186628, 33.978406),
                (-107.186630, 33.978388),
            ),
        ),
        # The hall beside the dome of 2.4 m.
        (
            "50dbc909-c86c-4f94-b270-7401d1dfe6e4",
            (
                (-107.189027, 33.985018),
                (-107.189001, 33.984955),
                (-107.189257, 33.984880),
                (-107.189308, 33.984863),
                (-107.189346, 33.984866),
                (-107.189335, 33.984917),
                (-107.189315, 33.984944),
                (-107.189284, 33.984945),
            ),
        ),
    ),
    tree_m=30,
    fitted=True,
    hilly=True,
    joined=True,
)

LINCOLN_LABORATORY_TEST_SITE = Structures(
    lidar="NM_NRCS_MiddleRioGrande_2017",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 6671, 5110, 6679, 5117),
    flights=(
        Flight(2024, Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO), height_km=6),
        Flight(
            2022, Seams("Seamlines_NM35_2022", _NEW_MEXICO), height_km=4.5, cost=0.3
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=5.8,
            cost=0.5,
        ),
        Flight(
            2018, Seams("NewMexico2018Seamlines", _NEW_MEXICO), height_km=3.9, cost=0.6
        ),
    ),
    # The two telescopes of LINEAR, on square houses.
    radomes=(
        Radome(
            "051638db-bb98-44b6-b77e-347930020b2b",
            (-106.6597489, 33.8179559),
            across=7.4,
            top=11.6,
            roof=6.2,
            wall=1.6,
        ),
        Radome(
            "East telescope of LINEAR",
            (-106.6591577, 33.8177674),
            across=7.2,
            top=11.7,
            roof=6.2,
            wall=1.9,
        ),
    ),
    # The three of GEODSS on their towers, and the others of the test site.
    unmapped_domes=(
        ("North-west dome of GEODSS", -106.6601508, 33.8172647, 6.4),
        ("North-east dome of GEODSS", -106.6596754, 33.8172658, 5.9),
        ("South dome of GEODSS", -106.6597345, 33.8170444, 6.6),
        ("Dome at the corner of the test site's hall", -106.6593244, 33.8180911, 6.2),
        ("North-east dome of the test site", -106.6589221, 33.8184235, 5.9),
    ),
    unmapped_buildings=(
        (
            "East telescope of LINEAR",
            (
                (-106.659105, 33.817811),
                (-106.659105, 33.817723),
                (-106.659198, 33.817723),
                (-106.659198, 33.817811),
            ),
        ),
        (
            "Annex of the west telescope of LINEAR",
            (
                (-106.659848, 33.817996),
                (-106.659796, 33.817996),
                (-106.659796, 33.817942),
                (-106.659848, 33.817942),
            ),
        ),
        (
            "Hut of the test site",
            (
                (-106.658908, 33.818255),
                (-106.658914, 33.818206),
                (-106.658836, 33.818195),
                (-106.658830, 33.818246),
            ),
        ),
        (
            "Workshop of the test site",
            (
                (-106.659581, 33.818237),
                (-106.659611, 33.818190),
                (-106.659447, 33.818122),
                (-106.659421, 33.818169),
            ),
        ),
        (
            "Workshop of GEODSS",
            (
                (-106.660071, 33.817025),
                (-106.660071, 33.816890),
                (-106.660187, 33.816890),
                (-106.660187, 33.817025),
            ),
        ),
    ),
    traced=(
        # GEODSS.
        (
            "07837285-7358-49c5-a030-50ffe7a9c2ec",
            (
                (-106.660201, 33.817221),
                (-106.660201, 33.817306),
                (-106.660097, 33.817306),
                (-106.660097, 33.817302),
                (-106.659727, 33.817302),
                (-106.659727, 33.817306),
                (-106.659624, 33.817306),
                (-106.659624, 33.817221),
                (-106.659712, 33.817221),
                (-106.659712, 33.817087),
                (-106.659680, 33.817087),
                (-106.659680, 33.817001),
                (-106.659786, 33.817001),
                (-106.659786, 33.817078),
                (-106.660181, 33.817078),
                (-106.660181, 33.817159),
                (-106.660110, 33.817159),
                (-106.660110, 33.817221),
            ),
        ),
        # The hall of the test site.
        (
            "42bcfea8-f857-4ddd-961c-15d1ef95ef00",
            (
                (-106.659326, 33.818054),
                (-106.659075, 33.817935),
                (-106.659014, 33.818029),
                (-106.659121, 33.818083),
                (-106.659012, 33.818277),
                (-106.659138, 33.818322),
                (-106.659284, 33.818116),
            ),
        ),
        # The west telescope of LINEAR.
        (
            "051638db-bb98-44b6-b77e-347930020b2b",
            (
                (-106.659701, 33.818005),
                (-106.659701, 33.817919),
                (-106.659794, 33.817919),
                (-106.659794, 33.818005),
            ),
        ),
    ),
    fitted=True,
    hilly=True,
)

TABLE_MOUNTAIN = Structures(
    lidar="CA_LosAngeles_1_B23",
    older_lidar="USGS_LPC_CA_SoCal_Wildfires_B2_2018_LAS_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5668, 5059, 5677, 5065),
    flights=(
        Flight(2024, Seams("2024_California_Image_Dates", _CALIFORNIA), height_km=2.2),
        Flight(
            2022, Seams("Seamlines_ca06_2022", _CALIFORNIA), height_km=2.4, cost=0.3
        ),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=3.7,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=5.0,
            cost=0.6,
        ),
    ),
    # The Ford Observatory, on a square house.
    radomes=(
        Radome(
            "973b1844-849d-4024-b163-72a519aefcca",
            (-117.6639384, 34.3821895),
            across=7.4,
            top=8.2,
            roof=4.4,
        ),
    ),
    # Two domes of the facility with something beside them.
    moved=(
        ("b197e202-7662-4ae0-96bb-7730351f6a3f", -0.1, -0.9, 7.4),
        ("b7dda2f7-a6a0-4de6-829f-45f12282ee05", 0.6, -0.4, 5.5),
    ),
    annexed=(
        "b197e202-7662-4ae0-96bb-7730351f6a3f",
        "b7dda2f7-a6a0-4de6-829f-45f12282ee05",
    ),
    traced=(
        (
            "973b1844-849d-4024-b163-72a519aefcca",
            (
                (-117.663974, 34.382230),
                (-117.663895, 34.382230),
                (-117.663903, 34.382155),
                (-117.663979, 34.382160),
            ),
        ),
    ),
    unmapped_domes=(
        ("North dome", -117.6819304, 34.3820036, 11.0),
        ("Dome on the east building", -117.6814153, 34.3820389, 4.5),
        ("South dome", -117.6821107, 34.3815230, 6.6),
        ("West dome", -117.6827769, 34.3817737, 6.2),
    ),
    tree_m=40,
    # Crowns have a median of 0.3, and 0.05 to 0.1 where it burnt after the lidar,
    # as have the cables.
    alive=0.15,
    fitted=True,
    hilly=True,
    joined=True,
)

GODDARD_GEOPHYSICAL_OBSERVATORY = Structures(
    lidar="USGS_LPC_MD_VA_Sandy_NCR_2014_LAS_2015",
    area=None,
    mapped=Box.of_tiles(14, 9386, 4636, 9395, 4643),
    flights=(
        Flight(
            2023, Seams("2023_Maryland_Image_Dates", "America/New_York"), height_km=5
        ),
        Flight(2021, Seams("Seamlines_MD24_2021", "America/New_York"), height_km=6.5),
        Flight(
            2018,
            Seams("Maryland2018Seamlines", "America/New_York"),
            height_km=5.5,
            off_km=0.1,
        ),
        Flight(2017, Seams("MD2017_Seamlines", "America/New_York"), height_km=8),
    ),
    # From where the lidar has their edges.
    moved=(
        ("accd9b15-91cd-4668-a786-454a169cd04e", 0.3, -0.9, 7.6),
        ("cd2a1c1b-f40b-4470-bc68-95432637b5db", 0.2, -0.8, 5.8),
        ("64f46d6c-f442-411a-b3a4-29a1c8f77f00", 0.1, -0.9, 5.6),
        ("d7210244-30c8-4d5d-bac9-5a5de2db89da", -0.2, -0.7, 3.8),
        # The 48-inch telescope.
        ("6198c73e-31f7-424d-aab1-87ac07d79b11", 6.5, 1.5, 9.4),
        ("39f4d2ff-ea13-4c45-aaac-e9722994a4bd", 0.2, -3.3, 6.6),
        ("fa99b62d-3437-4738-a6bf-fa1afa47d0ed", -1.6, 0),
        ("c47e1f10-471a-4ba6-a34a-1027785963cd", 0, -0.2, 6.2),
        ("5dfe8321-70d7-40a2-a382-91dc937ff442", 0.2, -0.3, 5.2),
    ),
    annexed=(
        "6198c73e-31f7-424d-aab1-87ac07d79b11",
        "39f4d2ff-ea13-4c45-aaac-e9722994a4bd",
    ),
    unmapped_domes=(("Radome by the road", -76.827017, 39.021421, 4.7),),
    # Newer than the lidar: their size and height are from the photos.
    radomes=(
        Radome(
            "fa99b62d-3437-4738-a6bf-fa1afa47d0ed",
            (-76.827922, 39.02071),
            across=4.9,
            top=6.3,
            roof=3.2,
        ),
        Radome(
            "c47e1f10-471a-4ba6-a34a-1027785963cd",
            (-76.826703, 39.02075),
            across=6.2,
            top=3.6,
            roof=0.5,
        ),
        Radome(
            "5dfe8321-70d7-40a2-a382-91dc937ff442",
            (-76.826907, 39.020614),
            across=5.2,
            top=3.1,
            roof=0.5,
        ),
        Radome(
            "Radome by the road",
            (-76.827017, 39.021421),
            across=4.7,
            top=4,
            roof=0.4,
        ),
    ),
    by_eye=(
        ("fa99b62d-3437-4738-a6bf-fa1afa47d0ed", 3.2),
        ("c47e1f10-471a-4ba6-a34a-1027785963cd", 3.6),
        ("5dfe8321-70d7-40a2-a382-91dc937ff442", 3.1),
        ("Radome by the road", 4),
    ),
    # DSN's 34 m antenna stands in for the 12 m one, tipped as in the photo, and for
    # the 5 m one.
    models=(
        Model(
            _DSN_34M,
            -76.8273,
            39.02201,
            height=None,
            heading=90,
            scale=12 / 34,
            tip=30,
        ),
        Model(_DSN_34M, -76.82654, 39.02192, height=None, heading=0, scale=5.5 / 34),
    ),
    stood=(
        *(
            Stood(year, lon, 39.02201 if across > 10 else 39.02192, across, height)
            for year in (2023, 2021, 2018, 2017)
            for lon, across, height in ((-76.82728, 14, 13), (-76.82654, 6.5, 6))
        ),
        # In the lidar, these are no trees: two trailers and a mast, gone since.
        Stood(2017, -76.828027, 39.020692, across=17, height=5),
        Stood(2017, -76.82775, 39.021265, across=6, height=11),
    ),
    # Two huts whose outlines have crowns alone.
    wooded=(
        Box.over(16, -76.82779, 39.02137, -76.82769, 39.02144),
        Box.over(16, -76.82808, 39.02118, -76.82798, 39.02125),
    ),
    tree_m=32,
    fitted=True,
    hilly=True,
)


USNO_WASHINGTON = Structures(
    lidar="USGS_LPC_MD_VA_Sandy_NCR_2014_LAS_2015",
    area=None,
    mapped=Box.of_tiles(14, 9367, 4647, 9370, 4650),
    flights=(
        # Its seams are published, but past one within the photo its strips go east
        # and west. The sun at 11:37 there.
        Flight(2023, day="2023-09-01", shadows=((-77.06694, 38.92139, -0.48, 0.58),)),
        Flight(2025, day="2025-08-26"),
        Flight(2021, Seams("Seamlines_MD24_2021", "America/New_York"), height_km=5),
        Flight(
            2018,
            Seams("Maryland2018Seamlines", "America/New_York"),
            height_km=5.5,
            off_km=0.2,
        ),
    ),
    # From where the lidar has their edges: the 26-inch refractor and two small ones.
    moved=(
        ("b2816ac9-d72b-4aa4-8447-a6f17d91c7ba", -0.2, -3, 14.4),
        ("400ba8ca-564b-46d6-acdf-bf1ec0130f05", -0.2, 0.8, 9.4),
        ("c31956de-2b20-4ba7-9a8b-defe80d077d0", -0.3, 0.9, 4.8),
    ),
    annexed=(
        "b2816ac9-d72b-4aa4-8447-a6f17d91c7ba",
        "400ba8ca-564b-46d6-acdf-bf1ec0130f05",
    ),
    unmapped_domes=(
        ("Dome of the main building", -77.066065, 38.920956, 8.4),
        ("Radome south of it", -77.066291, 38.920469, 5.8),
    ),
    # The round library at the east end of the main building.
    cones=(
        Cone(
            "9e3c4a0f-b068-4d8c-8f92-d5f0dc23c713",
            (-77.065309, 38.920957),
            sides=24,
            foot=16.4,
            top=1,
            start=13.6,
            height=18,
        ),
    ),
    # Newer than the lidar. The map has it 5 m too wide.
    traced=(
        (
            "228b9ce2-35fb-4179-95a3-a25f7294491d",
            (
                (-77.067056, 38.922266),
                (-77.066882, 38.922336),
                (-77.066697, 38.922028),
                (-77.066668, 38.922005),
                (-77.066315, 38.921828),
                (-77.066427, 38.921706),
                (-77.066739, 38.921872),
                (-77.066789, 38.921852),
            ),
        ),
    ),
    by_eye=(("228b9ce2-35fb-4179-95a3-a25f7294491d", 8.5),),
    tree_m=38,
    fitted=True,
    hilly=True,
)

JHU_APL = Structures(
    lidar="VA_UpperMiddleNeckQL2_B2_2018",
    area=None,
    mapped=Box.of_tiles(14, 9382, 4625, 9386, 4628),
    flights=(
        Flight(
            2023, Seams("2023_Maryland_Image_Dates", "America/New_York"), height_km=4.5
        ),
        Flight(2021, Seams("Seamlines_MD24_2021", "America/New_York"), height_km=5),
        Flight(
            2018,
            Seams("Maryland2018Seamlines", "America/New_York"),
            height_km=5.5,
            off_km=0.6,
        ),
        Flight(2017, Seams("MD2017_Seamlines", "America/New_York"), height_km=6.5),
    ),
    # The map has the 18.3 m dish as a square building. This is the round one below.
    moved=(("57a58302-842c-4db3-977f-f07b2849c2be", 0.3, -0.3, 7.8),),
    cones=(
        Cone(
            "57a58302-842c-4db3-977f-f07b2849c2be",
            (-76.89846, 39.1675),
            sides=24,
            foot=7.8,
            top=7.8,
            start=0.5,
            height=4,
        ),
        # What carries the dish.
        Cone(
            "57a58302-842c-4db3-977f-f07b2849c2be",
            (-76.89846, 39.1675),
            sides=24,
            foot=4.5,
            top=4.5,
            start=4,
            height=16.9,
        ),
    ),
    # It looks straight up in the photo. Its rim is 21.6 m over the ground.
    models=(
        Model(
            _DSN_34M,
            -76.89846,
            39.1675,
            height=None,
            heading=0,
            scale=18.3 / 34,
            alone=True,
            raised=7.7,
        ),
    ),
    stood=tuple(
        Stood(year, -76.89846, 39.1675, across=20, height=22)
        for year in (2023, 2021, 2018, 2017)
    ),
    tree_m=40,
    fitted=True,
    hilly=True,
)

ONDREJOV = Structures(
    lidar="dmpok_cz-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17724, 3645, 17734, 3652),
    flights=(
        Flight(
            2025,
            day="2025-06-21",
            # A picture from the north has the ground around the 2 m telescope, where
            # few buildings say it. From the roofs of the surface to those of the photo.
            leans=(
                ("ce87b8f1-9479-4643-a7f4-52b60b552540", 0.05, -0.46),
                ("23994fb9-9cd9-4e8b-892e-c8d65ee86f4e", 0.07, -0.45),
                ("0d647450-f3a1-4397-ba68-2bd176bc84a7", 0.01, -0.47),
                ("af6a33fa-caa3-4445-85cd-27ef602576a8", 0.02, -0.45),
                ("e2aba351-1400-476a-ad91-20aa462eb91f", 0, -0.49),
                ("190f0f06-8634-4292-b9cb-e609aee0e929", 0.01, -0.49),
                ("50fcf6f5-2d4f-4b92-8d4c-940949297e5b", 0, -0.5),
                ("79bae547-3ce6-401f-b29d-0881a8ae3dc5", 0.01, -0.5),
                ("585b6ec2-9230-4a02-b7be-7ec94f12844c", 0.09, -0.43),
                ("294ed50f-a394-40a2-93fd-4e93a8211bd2", 0.1, -0.49),
                ("90d0fcd3-11bb-4863-b988-a0c4622407ea", 0.11, -0.5),
                ("d13ace5f-d2d4-4845-a4a1-5d2c1306088f", 0.1, -0.52),
                ("92cf72a9-7426-433c-b55c-ad4442275b36", 0.1, -0.53),
                ("024040c3-c60a-40c2-a284-1242e95172ef", 0.08, -0.52),
                ("07b6e025-688a-4f14-b9eb-aef56c63f57f", 0.07, -0.53),
            ),
            # The sun at 14:02 UTC there.
            shadows=((14.781, 49.912, 0.894, 0.334),),
        ),
    ),
    bare=(
        "eb46a4ef-a44b-43b3-a34e-16de6d5aa2a7",  # the hut of the 7.5 m dish
        "6975010b-a632-4ff8-9937-e975fe9427e4",  # a hut under a tree
        "5b08d17c-5f2d-4a11-b103-6d0d340e9992",  # another
    ),
    moved=(
        ("ce87b8f1-9479-4643-a7f4-52b60b552540", 0.4, 0.5, 21),  # 2 m
        ("0d647450-f3a1-4397-ba68-2bd176bc84a7", -0.8, -1.5, 8.2),  # 0.65 m
        ("b013a936-2d88-46d4-9011-1d8614a9c02d", -1, -0.9, 5.2),
        ("b6888577-fe6e-4148-8d3b-cb3c54bebfbe", -0.2, 0.7, 5.4),
        ("5ace83a2-21e3-4b3b-b62a-05632e4ce464", -0.5, -0.6, 4.6),  # Pecný
        ("90d0fcd3-11bb-4863-b988-a0c4622407ea", -0.2, -3.3),
        ("d13ace5f-d2d4-4845-a4a1-5d2c1306088f", 0.4, -2.7),
    ),
    traced=(
        # The museum, wider than on the map.
        (
            "65a9df47-7786-46dd-b2fe-b54e85cb193b",
            (
                (14.781181, 49.909062),
                (14.781319, 49.909062),
                (14.781319, 49.908952),
                (14.781181, 49.908952),
            ),
        ),
    ),
    annexed=(
        "0d647450-f3a1-4397-ba68-2bd176bc84a7",
        "b013a936-2d88-46d4-9011-1d8614a9c02d",
        "b6888577-fe6e-4148-8d3b-cb3c54bebfbe",
    ),
    models=(
        Model(
            _DSN_34M,
            *_ONDREJOV_10M,
            height=None,
            heading=249,
            scale=10 / 34,
            tip=44,
        ),
        Model(
            _DSN_34M,
            *_ONDREJOV_7M,
            height=None,
            heading=249,
            scale=7.5 / 34,
            tip=44,
        ),
    ),
    stood=(
        Stood(2025, *_ONDREJOV_10M, across=13, height=11),
        Stood(2025, *_ONDREJOV_7M, across=10, height=8),
        # The SST-1M, which stays in the photo and is no tree.
        Stood(0, 14.78208, 49.91311, across=14, height=9),
    ),
    tree_m=38,
    hilly=True,
)


KLET = Structures(
    lidar="dmpok_cz-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17679, 3740, 17688, 3747),
    flights=(
        Flight(
            2025,
            day="2025-06-12",
            # A seam runs down the summit, and trees hide most of the edges.
            leans=(
                ("5d6a611a-9a8d-43a8-9d69-30b850dc4bac", 0.05, -0.38),
                ("527bc328-2864-4d35-98fb-39dd506555f1", 0.08, -0.4),
                ("cb3f30f8-1479-4492-ba1c-268178421bb0", 0.05, -0.38),
                ("092a6bb1-8323-47a4-a167-e8f636ea4ac3", 0, -0.36),
                ("804edb30-2162-4af8-acbe-be142ee44e85", 0, -0.34),
                ("91a14962-154c-41f7-9fec-22d4f8b44d97", 0.08, 0.46),
                ("a6e3077d-2c3f-4400-af14-1d4d540a35e3", 0.14, 0.44),
                ("9109031b-d4b0-4278-b7ea-3e247bfecfaf", 0, 0.5),
            ),
        ),
    ),
    bare=("d5d38bc0-6826-497f-9b5f-a4e8cfb40ce9",),  # torn down
    moved=(
        ("5d6a611a-9a8d-43a8-9d69-30b850dc4bac", -2.3, 5, 7.7),
        ("527bc328-2864-4d35-98fb-39dd506555f1", 0.1, -0.1, 8.2),
    ),
    annexed=(
        "5d6a611a-9a8d-43a8-9d69-30b850dc4bac",
        "527bc328-2864-4d35-98fb-39dd506555f1",
    ),
    tree_m=42,
    fitted=True,
    hilly=True,
)

_TORUN_32M = 18.564043, 53.095477

_TORUN_15M = 18.561072, 53.095497

TORUN = Structures(
    lidar="laser_pl-2024",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 18067, 3355, 18078, 3362),
    flights=(Flight(2025, day="2025-08-14"),),
    bare=(
        "a6794ff3-02a4-4566-8df1-f1113609fcf2",  # the 32 m dish
        "8b93b7cf-2c2c-4269-9d23-1a0339ea1786",  # the 15 m dish
        # On the map, not in the lidar.
        "85976a52-47dc-4851-8129-e76d32300e83",
        "dfae7d26-e9e9-44c4-a475-38ca1bc09c19",
        "17312220-d6fc-48d6-aff9-56ed1b4e2186",
        "87844043-e953-4e29-856d-f97fc7147012",
        "05a3f9bc-7caf-464f-a229-fa151fd83b90",
    ),
    moved=(
        ("8da425ec-cee7-4547-9904-95a7e4fb5eb7", -0.2, -1, 5.6),
        ("5913f1be-7ea1-46cb-9872-32358b3e85d6", -0.3, -0.3, 7.5),
        ("bea623bf-6cb7-4fad-af64-b01e494ce5b8", -1.1, 0, 6.7),
        ("1e1d7bc2-1cc1-44eb-b366-a55ea4b30dfe", -0.8, 0.2, 9.4),
    ),
    # As in the photo: the 32 m dish looks west, and the 15 m one straight up.
    models=(
        Model(
            _DSN_34M,
            *_TORUN_32M,
            height=None,
            heading=267,
            scale=32 / 34,
            tip=51,
        ),
        Model(_DSN_34M, *_TORUN_15M, height=None, heading=175, scale=15 / 34),
    ),
    stood=(
        Stood(2025, 18.563985, 53.095475, across=36, height=36),
        Stood(2025, *_TORUN_15M, across=18, height=16),
    ),
    tree_m=32,
    fitted=True,
    hilly=True,
)

BOROWIEC = Structures(
    lidar="laser_pl-2024",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17933, 3430, 17943, 3437),
    flights=(Flight(2025, day="2025-04-26"),),
    # On the map, not in the lidar.
    bare=(
        "8e2aafa1-c2ff-482f-8041-6ddfffbc8ce6",
        "c67ba642-238e-4418-beb2-435d84d1b2b9",
    ),
    moved=(
        ("a47ee941-247c-4ebf-a24d-af8040803134", 1.3, 0.3, 5.4),
        ("8429bd4e-8de6-4075-aef9-128bb8594143", -1.2, 0),
        ("7636db4e-3f41-4234-a148-8e3f1d2028b0", 4.6, 4),
    ),
    tree_m=36,
    fitted=True,
    hilly=True,
)

_TAUTENBURG_2M = "dd2eb3ff-a016-485e-b363-d14897456236"

TAUTENBURG = Structures(
    lidar="TH-2010-2013",
    # The saved files end in the middle of the southern two.
    area=(Box.of_tiles(14, 17449, 3551, 17450, 3552),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17447, 3549, 17452, 3553),
    flights=(
        Flight(
            2024,
            day="2024-04-07",
            # A true orthophoto: nothing leans. The edges of the second, in the wood,
            # fit crowns.
            leans=(
                (_TAUTENBURG_2M, 0, 0),
                ("c25f98ff-4cfa-4240-bc5d-e77b27b9e5e3", 0, 0),
            ),
            crowns=((11.7112, 0),),
            # Under clouds: nothing has a shadow.
            shadows=((11.7112, 50.98013, 0, 0),),
        ),
    ),
    # The small dome on the terrace, which has too few points for a ball.
    cones=(
        Cone(
            f"{_TAUTENBURG_2M} beside",
            (11.711202, 50.979978),
            sides=16,
            foot=3.6,
            top=2.5,
            start=6.7,
            height=8,
        ),
        Cone(
            f"{_TAUTENBURG_2M} beside",
            (11.711202, 50.979978),
            sides=16,
            foot=2.5,
            top=0.7,
            start=8,
            height=8.5,
        ),
    ),
    bare=("db7a6192-e33c-4aaa-8e76-17a27e2d21be",),  # antennas on the ground
    # Trees of the lidar that are gone from the photo: around the 2 m telescope, then
    # by the houses.
    stood=(
        Stood(2011, 11.710982, 50.98003, across=8, height=7),
        Stood(2011, 11.711533, 50.980311, across=9, height=7),
        Stood(2011, 11.711082, 50.980396, across=14, height=21),
        Stood(2011, 11.711368, 50.980412, across=9, height=18),
        Stood(2011, 11.711553, 50.980408, across=9, height=17),
        Stood(2011, 11.711578, 50.980484, across=8, height=19),
        Stood(2011, 11.710111, 50.981826, across=17, height=14),
        Stood(2011, 11.710224, 50.981824, across=17, height=14),
        Stood(2011, 11.709906, 50.981624, across=13, height=13),
    ),
    saved=tuple(
        f"las_{east}_{north}_1_th_2010-2013.laz"
        for east in (689, 690)
        for north in (5650, 5651)
    ),
    # Where the lidar has its ball.
    moved=((_TAUTENBURG_2M, -0.9, 2.0, 21.4),),
    annexed=(_TAUTENBURG_2M,),
    # Three huts whose outlines have crowns alone.
    wooded=(
        Box.over(14, 11.70928, 50.98146, 11.70954, 50.98165),
        Box.over(14, 11.71174, 50.98039, 11.7119, 50.98049),
    ),
    tree_m=43,
    # Beeches without leaves are at 0.16 and more, roofs and gravel at 0.1.
    alive=0.13,
    fitted=True,
    hilly=True,
)


def _tipped(
    year: int,
    place: tuple[float, float],
    across: float,
    hinge: float,
    arm: float,
    facing: float,
    tip: float,
) -> tuple[Stood, ...]:
    """A dish that looks ``tip`` degrees down from straight up, in steps to its upper
    edge. Its rim is ``arm`` metres from the hinge over ``place``."""
    down = math.radians(tip)
    return tuple(
        Stood(
            year,
            *_behind(*place, facing, 0.7 * back - arm * math.sin(down)),
            2 * math.sqrt((across / 2) ** 2 - back**2) + 2,
            hinge + arm * math.cos(down) + back * math.sin(down) + 1,
        )
        for back in (0, 0.15 * across, 0.3 * across)
    )


# Its dishes that are tipped in the photo: the place of the axis, where they face and how
# far they look down from straight up.
_DSS_54 = (-4.2540981, 40.4256172), 166, 30
_DSS_55 = (-4.2526344, 40.4242911), 194, 20
_DSS_56 = (-4.2520592, 40.4259604), 192, 23
_DSS_65 = (-4.2506955, 40.427204), 227, 33
_DSS_63 = (-4.2480132, 40.4312093), 165, 32
# Those that look up, with the metres across and to the top.
_DSS_53 = (-4.2534057, 40.4270767), 34.3, 37
_DSS_61 = (-4.2490241, 40.4286953), 34.3, 39
_DSS_66 = (-4.251418, 40.4299709), 26.4, 35


# Its axis, the metres across, those up to the hinge, where it faces and how far it looks
# down from straight up.
type _Dish = tuple[tuple[float, float], float, float, float, float]


class _Dishes(NamedTuple):
    """NASA's dish of 34 m, scaled, for each of the smaller ones of a station."""

    feet: tuple[tuple[str, float, float, float], ...]
    cones: tuple[Cone, ...]
    models: tuple[Model, ...]
    stood: tuple[Stood, ...]


def _dishes(
    station: str,
    photo: int,
    lidar: int,
    dishes: tuple[_Dish, ...],
) -> _Dishes:
    """``dishes`` as in the ``photo``. In the year of the ``lidar`` they can face any
    way."""
    feet, cones, models, stood = [], [], [], []
    for number, (place, across, hinge, facing, tip) in enumerate(dishes, 1):
        foot, raised = f"{station}, foot {number}", round(hinge - across / 2, 1)
        width = round(0.58 * across, 1)
        feet.append((foot, *place, width))
        cones.append(Cone(foot, place, 8, width, width, raised - 0.1, raised))
        models.append(
            Model(
                _DSN_34M,
                *place,
                height=None,
                heading=facing,
                scale=across / 34,
                tip=tip,
                raised=raised,
            )
        )
        stood += _tipped(photo, place, across, hinge, 0.29 * across, facing, tip)
        stood.append(
            Stood(lidar, *place, 1.2 * across + 2, round(hinge + 0.6 * across + 1, 1))
        )
    return _Dishes(*map(tuple, (feet, cones, models, stood)))


# An older kind than the model, 5 m higher, and one on another mount, 8 m higher.
_MADRID_RAISED = _dishes(
    "Madrid", 2023, 2024, ((_DSS_61[0], 34, 21.9, 45, 0), (_DSS_66[0], 26, 20.7, 0, 0))
)

MADRID_DEEP_SPACE = Structures(
    lidar="PNOA-2024-MAD",
    saved=(
        "PNOA_2024_MAD_393-4476_H30_NPC02.LAZ",
        "PNOA_2024_MAD_393-4477_H30_NPC02.LAZ",
        "PNOA_2024_MAD_394-4476_H30_NPC02.LAZ",
        "PNOA_2024_MAD_394-4477_H30_NPC02.LAZ",
    ),
    area=(Box.of_tiles(14, 15996, 4511, 15997, 4512),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 15992, 4508, 16001, 4515),
    flights=(
        Flight(
            2023,
            # Within some days, by the shadows of the dishes. The catalogue says July.
            day="2023-07-24",
            # Of the rims.
            leans=(
                ("be9ba543-8262-4741-a5d1-0503803398ae", 0.065, 0.008),
                ("4414a2d7-ed02-44d0-9161-f336466e9541", 0.09, -0.031),
                ("e9220ea5-d277-4c1b-b320-09005bc7f270", 0.096, 0.01),
                ("97c55894-50c1-4cc5-81e9-b29fe32dd5d9", 0.083, 0.044),
                ("a4d12428-cbb1-49c5-83ac-df1545fa4220", 0.118, 0.029),
                ("9454d06f-5007-4547-a248-fa9e558a113d", 0.137, 0.069),
                ("9db3f01c-555c-49ae-90cf-fa1b99f7b0e4", 0.099, 0.098),
                ("3c4b444b-ee41-4272-80b1-1859b72567d2", 0.163, 0.124),
            ),
            # That of the dishes. The sun at 14:08 UTC there.
            shadows=((-4.251, 40.427, 0.479, 0.33),),
        ),
    ),
    bare=(
        "be9ba543-8262-4741-a5d1-0503803398ae",  # DSS-54
        "4414a2d7-ed02-44d0-9161-f336466e9541",  # DSS-55
        "e9220ea5-d277-4c1b-b320-09005bc7f270",  # DSS-56
        "97c55894-50c1-4cc5-81e9-b29fe32dd5d9",  # DSS-53
        "a4d12428-cbb1-49c5-83ac-df1545fa4220",  # DSS-65
        "9454d06f-5007-4547-a248-fa9e558a113d",  # DSS-61
        "9db3f01c-555c-49ae-90cf-fa1b99f7b0e4",  # DSS-66
        "3c4b444b-ee41-4272-80b1-1859b72567d2",  # DSS-63
        "531606b3-b579-4773-8953-78d570ac35ed",  # a floor without walls
        "d3c7639c-8c24-4b10-8c8a-6ce13588e3eb",  # a slab
        "ae3f4415-887c-478d-aa3f-cdf7dbc20c91",  # a tree
        "bb5bd79e-1752-452c-ab5e-1cadda662247",  # a rock
    ),
    models=(
        *(
            Model(_DSN_34M, *place, height=None, heading=facing, scale=1, tip=tip)
            for place, facing, tip in (_DSS_54, _DSS_55, _DSS_56, _DSS_65)
        ),
        Model(
            _DSN_70M,
            *_DSS_63[0],
            height=None,
            heading=_DSS_63[1] - 90,
            scale=1,
            tip=_DSS_63[2],
        ),
        Model(_DSN_34M, *_DSS_53[0], height=None, heading=0, scale=1),
        *_MADRID_RAISED.models,
    ),
    cones=_MADRID_RAISED.cones,
    unmapped_domes=_MADRID_RAISED.feet,
    stood=(
        *(
            step
            for place, facing, tip in (_DSS_54, _DSS_55, _DSS_56, _DSS_65)
            for step in _tipped(2023, place, 34.3, 18.2, 9.9, facing, tip)
        ),
        *_tipped(2023, _DSS_63[0], 70.2, 33.1, 19.7, *_DSS_63[1:]),
        *(
            Stood(2023, *place, across + 2, height)
            for place, across, height in (_DSS_53, _DSS_61, _DSS_66)
        ),
        # In the lidar, these are no trees.
        *(
            Stood(2024, *place, 40, 39)
            for place, *_ in (_DSS_54, _DSS_55, _DSS_56, _DSS_65, _DSS_53, _DSS_61)
        ),
        Stood(2024, *_DSS_66[0], 30, 35),
        Stood(2024, *_behind(*_DSS_63[0], 154, -7), 75, 73),
    ),
    tree_m=28,
    fitted=True,
    hilly=True,
    domes=True,
)

# The axes of the dishes.
_CEBREROS_35M = -4.3675536, 40.4526879
_ESAC_15M = -3.951587, 40.4425449

CEBREROS = Structures(
    lidar="PNOA-2025-CYL",
    saved=(
        "PNOA_2025_CYL_383-4479_H30_NPC01.LAZ",
        "PNOA_2025_CYL_383-4480_H30_NPC01.LAZ",
        "PNOA_2025_CYL_384-4479_H30_NPC01.LAZ",
        "PNOA_2025_CYL_384-4480_H30_NPC01.LAZ",
    ),
    area=(Box.of_tiles(14, 15985, 4509, 15987, 4510),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 15982, 4506, 15990, 4513),
    flights=(
        Flight(
            2023,
            # Within some days, by the shadow of the dish. The catalogue says July.
            day="2023-07-20",
            leans=(("5cedb289-55a9-47aa-a7f0-772b0d4a8a53", -0.09, -0.3),),
            # The sun at 10:15 UTC there.
            shadows=((-4.3676, 40.4527, -0.59, 0.297),),
        ),
    ),
    # The house under the dish. That of the model is 7 m lower.
    cones=(
        Cone(
            "5cedb289-55a9-47aa-a7f0-772b0d4a8a53",
            _CEBREROS_35M,
            sides=8,
            foot=20.2,
            top=20.2,
            start=6.9,
            height=7,
        ),
    ),
    models=(
        Model(
            _DSN_34M,
            *_CEBREROS_35M,
            height=None,
            heading=126,
            scale=35 / 34,
            tip=27,
            raised=7,
        ),
    ),
    stood=(
        *_tipped(2023, _CEBREROS_35M, 35.3, 20.4, 15, 126, 27),
        Stood(2025, *_behind(*_CEBREROS_35M, 200, -4.5), 40, 41),
    ),
    tree_m=29,
    fitted=True,
    hilly=True,
    domes=True,
)

VILLAFRANCA = Structures(
    lidar="PNOA-2024-MAD",
    saved=("PNOA_2024_MAD_419-4478_H30_NPC02.LAZ",),
    area=(Box.of_tiles(14, 16024, 4510, 16024, 4510),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16020, 4507, 16028, 4514),
    flights=(
        Flight(
            2023,
            # Within some days, by the shadow of the dish. The catalogue says July.
            day="2023-07-20",
            leans=(("1ec238b2-76c6-454e-9289-0cbdd5762bfb", 0.055, -0.315),),
            # The sun at 14:14 UTC there.
            shadows=((-3.9516, 40.4425, 0.511, 0.313),),
        ),
    ),
    bare=(
        "2d6c35b4-17c0-4129-b9e4-f1eaa3143b20",  # cars
        "caa318a0-db58-47f8-85ab-c7a5b76465fc",  # a slab
    ),
    # Under the dish, whose model is lower.
    cones=(
        Cone(
            "1ec238b2-76c6-454e-9289-0cbdd5762bfb",
            _ESAC_15M,
            sides=8,
            foot=8.6,
            top=8.6,
            start=2.6,
            height=2.7,
        ),
    ),
    models=(
        Model(
            _DSN_34M,
            *_ESAC_15M,
            height=None,
            heading=178,
            scale=15 / 34,
            tip=52,
            raised=2.7,
        ),
    ),
    stood=(
        *_tipped(2023, _ESAC_15M, 15.1, 10.3, 4.3, 178, 52),
        # Its mount.
        Stood(2023, *_ESAC_15M, 12, 11),
        Stood(2024, *_behind(*_ESAC_15M, 180, -2), 18, 19),
    ),
    # Trees mislead the search.
    moved=(
        ("c8ce12cc-076c-4753-a135-56737b376458", 0, 0),
        ("d5d7019c-d24b-4035-9f75-560726850711", 0, 0),
        ("dd266430-2f63-4183-8def-e1b69563e7f9", 0, 0),
        ("e5dc4bc9-de54-446c-b115-25012f8a13cf", 0, 0),
    ),
    tree_m=34,
    fitted=True,
    hilly=True,
    domes=True,
)

# The axes of the dish of 40 m and of the RAEGE's of 13 m.
_YEBES_40M = -3.0868474, 40.5246796
_YEBES_13M = -3.0885248, 40.5234778

YEBES = Structures(
    lidar="PNOA-2025-CLM-ESTE",
    saved=(
        "PNOA_2025_CLM-ESTE_492-4486_H30_NPC01.LAZ",
        "PNOA_2025_CLM-ESTE_492-4487_H30_NPC01.LAZ",
    ),
    area=(Box.of_tiles(14, 16102, 4502, 16103, 4503),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16098, 4499, 16107, 4506),
    flights=(
        Flight(
            2024,
            # Within some days, by the shadows of the dishes. The catalogue says July.
            day="2024-07-15",
            leans=(
                ("29343f2a-9745-4403-ae71-792cdf3d6570", 0.145, 0.13),
                ("db622faa-ef31-4a2a-9777-204f00214ab7", 0.15, 0.135),
                ("0deef16c-2837-48dc-8415-cfd4fb068791", 0.14, 0.09),
            ),
            # The sun at 12:03 UTC there.
            shadows=((-3.0868, 40.5247, -0.066, 0.346),),
        ),
    ),
    bare=("29343f2a-9745-4403-ae71-792cdf3d6570",),  # the dish of 40 m
    # The tower of the dish of 13 m, whose model is lower.
    cones=(
        Cone(
            "db622faa-ef31-4a2a-9777-204f00214ab7",
            _YEBES_13M,
            sides=8,
            foot=7.7,
            top=7.7,
            start=5.1,
            height=5.2,
        ),
    ),
    models=(
        # Its rim is 2 m lower than the real one.
        Model(_DSN_34M, *_YEBES_40M, height=None, heading=233, scale=40 / 34, tip=28),
        Model(
            _DSN_34M,
            *_YEBES_13M,
            height=None,
            heading=200,
            scale=13.2 / 34,
            tip=13.5,
            raised=5.2,
        ),
    ),
    stood=(
        *_tipped(2024, _YEBES_40M, 40.4, 15.3, 19, 233, 28),
        *_tipped(2024, _YEBES_13M, 13.4, 8.9, 7, 200, 13.5),
        Stood(2025, *_YEBES_40M, 44, 45),
        Stood(2025, -3.0885585, 40.5234613, 18, 18),
    ),
    # It has a flat roof.
    heights=(("219e569b-5256-4dd3-8b2d-c733789baefc", 3.1),),
    moved=(
        # The dome of the double astrograph.
        ("fff36a01-7651-48a5-9e52-fff8823ab817", -0.4, -0.7, 9),
        # The solar tower.
        ("b8266809-a341-4c18-86b6-1d833fc08516", -1, -2.4),
        # Trees mislead the search.
        ("1737495c-fc05-4551-bd86-4762101e852a", 0, 0),
        ("8104155d-999f-43a1-b1c9-d0e55a96fa4b", 0, 0),
        ("628f9395-8c94-439b-b716-2af50a8160dc", 0, 0),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

JAVALAMBRE = Structures(
    lidar="PNOA-2023-ARA",
    saved=("PNOA_2023_ARA_669-4435_H30_NPC02.laz",),
    area=(Box.of_tiles(14, 16291, 4546, 16291, 4547),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16287, 4543, 16295, 4550),
    flights=(
        Flight(
            2024,
            # Within some days, by the shadows of the domes. The catalogue says August.
            day="2024-08-12",
            # Of the domes.
            leans=(
                ("0099e683-4596-4b5e-a185-c0d3df506c9a", 0.06, 0.29),
                ("56fab730-2d26-4ded-ad12-047ae9039e31", 0.11, 0.53),
            ),
            # The sun at 12:19 UTC there.
            shadows=((-1.0164, 40.0423, 0.045, 0.465),),
        ),
    ),
    bare=("d58f7161-9ff0-4c1c-bc43-b3429407b6de",),  # flat
    # As the lidar has the domes of the JST and of the JAST80.
    moved=(
        ("0099e683-4596-4b5e-a185-c0d3df506c9a", -1.1, -1.9, 12.4),
        ("56fab730-2d26-4ded-ad12-047ae9039e31", -0.4, -1.3, 7),
    ),
    unmapped_domes=(("Javalambre small dome", -1.0166581, 40.0424548, 3.4),),
    traced=(
        # The wing of the JST, which the map has too short.
        (
            "64f56d36-4b67-4365-99aa-c51b865e5f71",
            (
                (-1.0164679, 40.0420802),
                (-1.0161586, 40.0421703),
                (-1.0161315, 40.0421126),
                (-1.0164407, 40.0420225),
            ),
        ),
    ),
    mistaken=("b760048d-0700-4c23-afb8-b84df6181bd6",),
    fitted=True,
    hilly=True,
    domes=True,
)

MALLORCA_OBSERVATORY = Structures(
    lidar="PNOA-2024-BAL",
    saved=(
        "PNOA_2024_BAL_495-4388_H31_NPC03.laz",
        "PNOA_2024_BAL_495-4389_H31_NPC03.laz",
    ),
    area=(Box.of_tiles(14, 16651, 4583, 16652, 4584),),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16648, 4580, 16656, 4587),
    flights=(
        Flight(
            2024,
            # Within some days, by the shadows of the domes. The catalogue says May.
            day="2024-05-16",
            # Of the dome.
            leans=(("Planetarium", 0.04, -0.05),),
            # The sun at 10:59 UTC there.
            shadows=((2.9505, 39.6425, -0.2, 0.37),),
        ),
    ),
    moved=(
        # Small domes, which the map has as squares.
        ("c169f483-6945-4ed2-9aa8-98c9c2da1c36", -0.8, 0, 3.6),
        ("6ee152d7-4cc0-4e58-81bd-dca385da00fa", -1, -0.5, 3.6),
        ("136f362e-8002-4761-ac9b-ab023956d854", -0.6, -0.3, 3.6),
        ("9abdecf0-b228-4b70-b3f3-3e00a58bd847", -0.4, 0.3, 3.6),
        ("301e578b-8f58-4598-8a43-dbcca358967a", -0.5, 0, 3.6),
        ("cf38eab5-d4cb-472c-8426-295d08665fe7", -0.1, 0, 3.6),
        ("36aaf791-1fd0-4b6b-9f00-cb4563d844ad", -0.2, 0.2, 3.6),
        # Trees mislead the search.
        *(
            (building, 0, 0)
            for building in (
                "03f09b3a-1fba-44d7-b299-ed9973d33997",
                "2916283e-2fc3-41fe-bb09-68c25e1c6202",
                "2cff6262-b2eb-4ab8-b829-c9b38c755e4d",
                "36d217b3-5bcc-4cca-969c-dde7fb1a08de",
                "3f82c135-c916-4d48-ae1f-60c52d8bafd2",
                "50b6ac43-8e1f-43bc-8fdb-1b54ab3e8345",
                "6edb92ae-ccfd-42bf-910a-e32d1e8eed07",
                "739cb050-edba-4c7b-b6dd-08509e9a12f4",
                "75dc6bc5-91ca-41a1-baac-24d64c7e3bee",
                "85188d61-60f5-43a2-b64d-b8b510a39df0",
                "89bfc806-e884-49b9-935d-b968310f1fb6",
                "8f5a2d81-5a0c-4f32-ba35-870816ce81e6",
                "91994211-feba-42f5-8b32-960f7d63a94d",
                "99d8af0a-6ee1-4a48-8960-846a79b6a378",
                "a17b46bd-c62f-43ad-9471-a930987ec0f1",
                "a24f6c74-f379-4f1a-9050-f5ef9ea73dec",
                "a5efe9ce-e175-4158-a387-460b20c47e33",
                "be5071b2-991e-4eac-b89e-38b70f1cc8a7",
                "c846cfdc-328c-4db5-86dd-1f620c95ef52",
                "d414957d-5c87-4fbe-935b-4e7133a96837",
                "da03f16f-a291-421b-a4a9-29a7636a654b",
                "dba756cb-6973-45e5-aa25-6d558bb17c73",
                "e4479084-0254-4bc0-983a-fa1167cd16de",
                "e4a0599a-5761-4fad-8c09-c6d7a912ffc5",
                "e8977a27-056a-4334-abe3-ebbb0c75de9b",
                "f12b5201-e6fd-49e8-a43e-0971d13eea77",
                "f3589d06-0211-41ca-ac5d-eca4224aabb7",
                "f4ca11ff-d855-4b87-a432-ac7ba0ba967c",
                "f8983cb6-abe7-4772-838c-a649520f584a",
            )
        ),
    ),
    # Those of the planetarium and of the two telescopes on their building.
    unmapped_domes=(
        ("Costitx planetarium dome", 2.9503864, 39.6423194, 14.1),
        ("Costitx west dome", 2.9506888, 39.6428539, 4.9),
        ("Costitx east dome", 2.9508876, 39.6428397, 4.1),
        ("Costitx open dome", 2.9512017, 39.6428465, 3.6),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

# The axes of the dish of 25 m and of the two of 13 m.
_ONSALA_25M = 11.91779, 57.39307
_ONSALA_13M = (11.91894, 57.393092), (11.919741, 57.393613)

ONSALA = Structures(
    lidar="laserdata_skog-2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17463, 2963, 17475, 2971),
    flights=(
        Flight(
            2026,
            day="2026-04-23",
            leans=(
                # Of the dishes of 13 m and of the radome.
                ("7d44fd3b-1336-442a-bdc2-d1fec435c960", 0.6, 0.02),
                ("Onsala 13 m, north-east", 0.6, 0.02),
                ("f58c71c0-afce-43e9-ae9c-26653dcad791", -0.27, 0.07),
                ("09dc828f-4446-4b2d-b013-1b15e0b81b6b", -0.25, 0.06),
            ),
            # Between the dishes and the radome, where nothing tall stands.
            split=((11.9225, 57.385), (11.9225, 57.405)),
            # The sun at 13:52 UTC there.
            shadows=((11.922, 57.395, 1.075, 0.868),),
        ),
    ),
    bare=(
        "95d98c83-0405-48d3-a014-1d59ce6b4acb",  # a passage that is gone
        "32e89ee5-8265-40ac-bceb-78d02b78995d",  # containers
        "207bb31c-3e03-432e-b960-fe1a5b2c84bb",  # nothing in the photo
        "fed26c61-e402-4d2e-8d62-f7af71dda0a3",  # the same
    ),
    cones=(
        # The pillar of the dish of 25 m, then its machinery.
        Cone(
            "Onsala 25 m",
            (11.917765, 57.393068),
            sides=24,
            foot=7.4,
            top=3.8,
            start=0.5,
            height=12.3,
        ),
        Cone(
            "Onsala 25 m",
            (11.917765, 57.393068),
            sides=24,
            foot=3.8,
            top=3,
            start=12.3,
            height=16,
        ),
        # The towers of those of 13 m.
        *(
            cone
            for building, place in zip(
                ("7d44fd3b-1336-442a-bdc2-d1fec435c960", "Onsala 13 m, north-east"),
                _ONSALA_13M,
                strict=True,
            )
            for cone in (
                Cone(building, place, 8, foot=7.8, top=5, start=0.5, height=6.5),
                Cone(building, place, 8, foot=5, top=4.9, start=11.7, height=11.8),
            )
        ),
    ),
    radomes=(
        # Its foot is where the ball meets it, out of sight.
        Radome(
            "f58c71c0-afce-43e9-ae9c-26653dcad791",
            (11.9263542, 57.3958343),
            across=30.9,
            top=29.3,
            roof=5,
        ),
    ),
    models=(
        Model(
            _DSN_34M,
            *_ONSALA_25M,
            height=None,
            heading=81,
            scale=25.6 / 34,
            tip=72,
            alone=True,
            raised=2.4,
        ),
        *(
            Model(
                _DSN_34M,
                *place,
                height=None,
                heading=0,
                scale=13.2 / 34,
                alone=True,
                raised=4.8,
            )
            for place in _ONSALA_13M
        ),
    ),
    stood=(
        *_tipped(2026, _ONSALA_25M, 25.8, 16.1, 7.5, 81, 72),
        *(Stood(2026, *place, 15.2, 18) for place in _ONSALA_13M),
        # In the lidar they look north.
        Stood(2019, *_ONSALA_25M, 32, 30),
        *(Stood(2019, *place, 18, 20) for place in _ONSALA_13M),
    ),
    moved=(
        ("f58c71c0-afce-43e9-ae9c-26653dcad791", 2.7, 1.7, 25.4),
        ("7d44fd3b-1336-442a-bdc2-d1fec435c960", -5.3, -4.7, 7.8),
        # Trees or a roof beside them mislead the search.
        ("40499d2d-2141-425e-9111-0ef5b5e12551", 0, 0),
        ("7880d726-dc3a-44d4-9e6a-ad03b56fccb9", 0, 0),
        ("9f120eaa-53e4-42de-bed2-298743d59d30", 0, 0),
        ("ae18632c-7adf-4b50-b27d-b6b93bec6747", 0, 0),
        ("ca7d8b73-d91c-4a2c-8d75-928a49432200", 0, 0),
        ("fa39be25-e9f7-43f3-9817-fadfd5feebb4", 0, 0),
        ("530c60e4-f5ee-497f-87bd-0f804902795d", 0, 0),
        ("6e927901-4503-46a9-ac19-6d1055aea3ec", 0, 0),
        ("2b8eded9-cba0-44bc-8b4e-20c78678e0b6", 0, 0),
    ),
    unmapped_domes=(
        ("Onsala 25 m", 11.917765, 57.393068, 7.4),
        ("Onsala 13 m, north-east", 11.919741, 57.393613, 7.8),
    ),
    # Newer than the lidar.
    unmapped_buildings=(
        (
            "Onsala, wing by the radome",
            (
                (11.9268825, 57.3957377),
                (11.9270017, 57.3956685),
                (11.9272684, 57.3958123),
                (11.9271326, 57.3958796),
            ),
        ),
    ),
    traced=(
        # The laboratory by the dish of 25 m, newer than the lidar.
        (
            "2dbfaf5a-3239-4382-8706-79be06270ba5",
            (
                (11.9181083, 57.3933950),
                (11.9182916, 57.3933321),
                (11.9185667, 57.3935140),
                (11.9183542, 57.3935522),
            ),
        ),
        # The building by the radome, without its new wing.
        (
            "15f0a12c-ae19-4007-baff-0ce780225b2c",
            (
                (11.9263800, 57.3963072),
                (11.9262166, 57.3962201),
                (11.9263666, 57.3961392),
                (11.9263800, 57.3961464),
                (11.9265633, 57.3960476),
                (11.9264233, 57.3959731),
                (11.9265267, 57.3959174),
                (11.9266483, 57.3959829),
                (11.9269867, 57.3958006),
                (11.9271001, 57.3958617),
                (11.9266833, 57.3960871),
                (11.9267334, 57.3961132),
                (11.9265150, 57.3962309),
                (11.9265183, 57.3962327),
            ),
        ),
    ),
    # The roof of the first slopes, from 3 to 6 m.
    by_eye=(
        ("2dbfaf5a-3239-4382-8706-79be06270ba5", 5),
        ("Onsala, wing by the radome", 4.5),
    ),
    tree_m=28,
    fitted=True,
    hilly=True,
)

URANIBORG = Structures(
    lidar="laserdata_skog-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17534, 3099, 17545, 3106),
    flights=(
        Flight(
            2026,
            day="2026-04-23",
            leans=(
                # Of the spire.
                ("a6599b7c-a77f-4091-9505-087ccbbb5fa1", 0.5, 0.1),
                # Of the ridges and eaves of a hall and of two houses, and 0.33 more or
                # less a km from them: the pictures take rows of like houses wrong.
                ("58e5eb9e-aae1-4692-a2c4-adf330eab589", -0.4, 0),
                ("758a7e12-9b42-4f89-9057-ed2a65bfabe8", 0.45, 0),
                ("c6c5fa2a-0e00-49a1-bba8-dea651d845b7", -0.15, 0),
                *(
                    (building, -0.5, 0)
                    for building in (
                        "54c43721-1cb3-4790-8af7-cbceb24abff7",
                        "b5f60a9e-1ce2-4c6c-b311-1ad618988b62",
                        "729e6f53-161a-4bf5-b525-c481e80d2839",
                    )
                ),
                *(
                    (building, -0.45, 0)
                    for building in (
                        "747e97aa-bdf4-4159-b339-79612963ff35",
                        "5529e42f-28f3-4ca3-ade2-82282f409a13",
                        "98e3cf9a-0086-491f-8f49-5e934a78efe9",
                        "7da6e7a5-8212-4b65-9ef2-1dd0572fe939",
                        "9b3c2cde-432a-4602-b193-05f028000407",
                        "99518055-f014-46e8-a0b3-d3b879303b4e",
                        "211782a7-fcaf-48bc-b5b7-eff5bdac25b1",
                        "94bcc218-8be4-416a-80e2-9be14925996a",
                        "1e733f06-ef8c-43ae-95fe-c5687f77bc32",
                    )
                ),
                *(
                    (building, -0.42, 0)
                    for building in (
                        "8cdc72fb-31a1-4dc5-87e3-e9f3150b2a1d",
                        "d20a5290-bfa9-43ff-bb0a-aa02464e2e98",
                        "6f4470bd-de39-43ec-9a66-139bb7029a56",
                        "1cc109ab-ae1a-4075-999d-62cb018210eb",
                        "3b10a42b-8a5d-466f-be28-88c943faf539",
                    )
                ),
            ),
            # Between two strips, by the walls that show.
            split=(
                (12.6945, 55.9),
                (12.6945, 55.9079),
                (12.6964, 55.9081),
                (12.6964, 55.9086),
                (12.695, 55.9097),
                (12.6901, 55.91),
                (12.6901, 55.9119),
                (12.6936, 55.9121),
                (12.6938, 55.9147),
                (12.6925, 55.9165),
                (12.6925, 55.925),
            ),
            # That of the spire. The sun at 14:09 UTC there.
            shadows=((12.6956, 55.9082, 1.23, 0.785),),
        ),
    ),
    cones=(
        # The tower of the museum, an old church, and its spire.
        Cone(
            "a6599b7c-a77f-4091-9505-087ccbbb5fa1",
            (12.695435, 55.908172),
            sides=4,
            foot=7.2,
            top=7.2,
            start=21.9,
            height=22,
            turn=55,
        ),
        Cone(
            "a6599b7c-a77f-4091-9505-087ccbbb5fa1",
            (12.695435, 55.908172),
            sides=4,
            foot=4.2,
            top=0.3,
            start=22,
            height=35.4,
            turn=55,
        ),
    ),
    # The copper roofs of Stjerneborg's cellars, as the lidar has them.
    radomes=(
        Radome(
            "b234605c-395c-4804-8021-bb237b3deb45",
            (12.69707, 55.906851),
            6.3,
            top=4.3,
            roof=2.4,
        ),
        Radome(
            "544c3910-8e50-4968-8526-adde312c7720",
            (12.697, 55.906874),
            4.9,
            top=1.5,
            roof=0.3,
        ),
        Radome(
            "4455cbe7-3a07-4211-a2d3-3559cfe19db0",
            (12.697163, 55.906871),
            2.7,
            top=1.3,
            roof=0.3,
        ),
        Radome(
            "9c317481-b7a6-411e-8834-d0ad623dfcce",
            (12.697029, 55.906922),
            3,
            top=1.7,
            roof=0.3,
        ),
        Radome(
            "394f3f95-5bbf-4afa-89e0-edfbb59e4385",
            (12.697131, 55.906921),
            3,
            top=1.8,
            roof=0.4,
        ),
    ),
    bare=(
        "2db893f9-b5a8-42f4-9551-679df403483f",  # stones in the plan of the castle
        "18b1400d-1c3c-48c8-9c6c-20e5c804886c",  # a garden
        "322d8e68-3b8b-43b9-8303-5268f9246df6",  # a road
        "8aa02d10-5016-44ad-bda2-3f3b29876294",  # a pool
        "bccc18b5-b878-42fc-80bb-214e8c4d9d67",  # a playground
        "eff379d2-927a-48b8-9b0f-2c857b4a0b43",  # a grave
    ),
    moved=(
        # Stjerneborg.
        ("b234605c-395c-4804-8021-bb237b3deb45", 1.1, -0.7, 5.8),
        ("544c3910-8e50-4968-8526-adde312c7720", 2, -0.7, 4.2),
        ("4455cbe7-3a07-4211-a2d3-3559cfe19db0", 1.7, -0.9, 2.6),
        ("9c317481-b7a6-411e-8834-d0ad623dfcce", 1.6, -0.9, 3),
        ("394f3f95-5bbf-4afa-89e0-edfbb59e4385", 1.5, -0.8, 3),
        # A pavilion in the garden of Uraniborg.
        ("e82afac3-b28c-419b-9764-c7bca152a3dc", 1.3, 0, 3.7),
        # Trees or a roof beside them mislead the search.
        ("0103935e-3b9b-447d-b5c1-754c421d5044", 0, 0),
        ("17e05470-760b-4ab5-ab99-1ab9d66c8cad", 0, 0),
        ("48e48449-5a59-470f-89a3-540d060dd6c5", 0, 0),
        ("6cb539b1-98eb-4d63-91da-4f4d93f6f03a", 0, 0),
        ("72d66bf0-ea31-48bd-84e6-0d60a1649d13", 0, 0),
        ("dd67b17c-344e-44ac-9894-6a56432cbb57", 0, 0),
        ("eb1bbf95-f329-4ac9-8819-9e9d86275f14", 0, 0),
    ),
    # As the lidar has them.
    traced=(
        # The museum, with its tower.
        (
            "a6599b7c-a77f-4091-9505-087ccbbb5fa1",
            (
                (12.6954190, 55.9081289),
                (12.6953547, 55.9081804),
                (12.6954072, 55.9082010),
                (12.6953787, 55.9082238),
                (12.6956937, 55.9083475),
                (12.6957235, 55.9083471),
                (12.6957656, 55.9083526),
                (12.6957971, 55.9083430),
                (12.6958247, 55.9083210),
                (12.6958240, 55.9082933),
                (12.6957964, 55.9082715),
                (12.6958132, 55.9082518),
                (12.6954982, 55.9081281),
                (12.6954715, 55.9081495),
            ),
        ),
        # Sankt Ibbs kyrka, with its porch.
        (
            "33ef4e5f-c087-4583-b7d4-db70ff7c51eb",
            (
                (12.6761684, 55.9104795),
                (12.6763232, 55.9105028),
                (12.6763273, 55.9104941),
                (12.6764976, 55.9105197),
                (12.6765018, 55.9105110),
                (12.6766210, 55.9105289),
                (12.6766591, 55.9104491),
                (12.6763387, 55.9104009),
                (12.6763627, 55.9103506),
                (12.6762389, 55.9103320),
            ),
        ),
    ),
    tree_m=37,
    fitted=True,
    hilly=True,
)

TARTU_OBSERVATORY = Structures(
    lidar="maaruum_tava-2023",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 18786, 2885, 18798, 2891),
    flights=(Flight(2025, day="2025-06-15"), Flight(2023, day="2023-04-20")),
    # The old weather station, taken down before both flights.
    bare=(
        "377ae431-3843-40a6-a8f1-2d179dd95c94",
        "7e9f899f-2fb0-47ed-a264-78ce99dc307a",
    ),
    fitted=True,
    domes=True,
)

EISCAT_KIRUNA = Structures(
    lidar="laserdata_skog-2022",
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 5906, 3418, 5913, 3423),
    flights=(Flight(2025, day="2025-07-13"),),
    # The dish of EISCAT, which the lidar has and the photo has not.
    stood=(Stood(2022, 20.43387, 67.86063, across=44, height=40),),
    fitted=True,
    domes=True,
)


def _in_other_years(
    dishes: tuple[_Dish, ...], poses: dict[int, tuple[tuple[float, float], ...]]
) -> tuple[Stood, ...]:
    """What hides the ground in more photos: for each dish, where it faces there and
    how far it looks down."""
    return tuple(
        spot
        for year, ways in poses.items()
        for (place, across, hinge, *_), way in zip(dishes, ways, strict=True)
        for spot in _tipped(year, place, across, hinge, 0.29 * across, *way)
    )


_KIRUNA_DISHES = _dishes(
    "Kiruna Station",
    2021,
    2022,
    (
        ((20.964328, 67.857123), 15, 12.8, 29, 71),
        ((20.966895, 67.858433), 13, 8.3, 40, 43),
    ),
)

KIRUNA_STATION = Structures(
    lidar="laserdata_skog-2022",
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 5901, 3401, 5904, 3405),
    flights=(
        Flight(
            2021,
            day="2021-07-04",
            leans=(
                ("5c4009cf-a912-4a74-a621-01b5384f37b3", 0.55, -0.02),
                ("78d3bd60-1de3-4e6f-a567-627557d489d1", 0.55, -0.02),
                ("c1cb91de-7360-4b1f-b783-7228badffb5f", 0.59, -0.02),
            ),
            # The sun at 10:10 UTC there.
            shadows=((20.965, 67.857, -0.17, 1),),
        ),
    ),
    bare=(
        # Kiruna-1 and Kiruna-2, which turn.
        "1618de55-7b55-4eb5-a6ed-ac9a3d256827",
        "eebf4c96-10cb-4f3e-8d75-32e4e99ef0b0",
        # Nothing in the photo and the lidar.
        "acb7d41b-4e1f-4184-9d0f-4ad1bd5fd1f1",
    ),
    cones=_KIRUNA_DISHES.cones,
    models=_KIRUNA_DISHES.models,
    stood=(
        *_KIRUNA_DISHES.stood,
        # A small dish that is only in the photo.
        Stood(2021, 20.961195, 67.856973, across=6, height=6.5),
        Stood(2022, 20.961195, 67.856973, across=8, height=7),
    ),
    unmapped_domes=_KIRUNA_DISHES.feet,
    fitted=True,
)

_ESRANGE_DISHES = _dishes(
    "Esrange",
    2021,
    2022,
    (
        ((21.064408, 67.875749), 12.4, 9.3, 210, 80),
        ((21.061634, 67.875190), 12.4, 9.9, 210, 80),
        ((21.061701, 67.877261), 7.7, 9.6, 0, 4),
        ((21.061706, 67.878648), 7.9, 5.1, 150, 85),
        ((21.063382, 67.878152), 9.3, 7.4, 294, 72),
        ((21.052537, 67.888332), 7.6, 6.4, 222, 80),
        ((21.055617, 67.888806), 8, 7.4, 277, 72),
        ((21.077932, 67.885234), 11.3, 6.4, 197, 75),
        ((21.078347, 67.885191), 9.2, 5, 197, 75),
        ((21.078740, 67.885156), 6.8, 4.6, 190, 72),
        ((21.065631, 67.889542), 12.9, 9, 194, 86),
        ((21.063070, 67.890412), 12.9, 9.9, 218, 78),
        ((21.067899, 67.882118), 10.1, 9, 5, 73),
        ((21.06045, 67.883189), 10.2, 8.6, 9, 88),
        ((21.063349, 67.883671), 10.2, 9, 6, 73),
        ((21.065494, 67.882772), 10.2, 9.2, 7, 73),
        ((21.060768, 67.884232), 5.8, 6, 8, 78),
        ((21.059911, 67.884355), 7.3, 4.9, 332, 83),
        ((21.057383, 67.891890), 13.3, 10.8, 359, 76),
        ((21.061335, 67.891727), 7.3, 8.3, 8, 80),
        ((21.050486, 67.891634), 12.9, 9.9, 249, 78),
        ((21.059241, 67.889017), 13.6, 10.4, 359, 84),
        ((21.053243, 67.889527), 12.9, 10, 63, 78),
        ((21.074768, 67.894580), 9.3, 5, 199, 75),
        ((21.037985, 67.879040), 11.8, 10.8, 175, 90),
        ((21.030834, 67.878679), 12.6, 9.8, 17, 74),
        ((21.031036, 67.880575), 12.9, 10.4, 20, 72),
    ),
)
_SKYLARK = "e54af043-47b1-478c-9e11-d02e89832bf1"
_BIG_RADOME = "86b5ff61-0d90-48dd-bc52-1da9d20397bd"

ESRANGE = Structures(
    lidar="laserdata_skog-2022",
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 5894, 3394, 5903, 3404),
    flights=(
        Flight(
            2021,
            day="2021-07-04",
            leans=(
                ("3dac4e37-0ee8-41e9-82ce-a5d0b784e3bb", 0.05, -0.03),
                ("8200cb51-c9d8-48f5-93d7-564eef49bf91", 0.13, -0.03),
                ("911641c2-93bb-4364-9a80-6c2f45c1cffc", 0.16, -0.05),
                (_BIG_RADOME, 0.165, -0.05),
                ("98e3cc18-b6d2-4f8c-8d59-61add09f5d4a", 0.2, -0.05),
                ("7eda7e2b-bbfd-42cc-8a1e-866eaf60474d", 0.24, -0.05),
                ("3eac4bdd-78bd-4823-8bbf-e2c33930eee7", 0.25, -0.06),
                ("e6d8f715-ab72-4046-928d-c427ad1f03b9", 0.25, -0.06),
                (_SKYLARK, 0.32, -0.05),
                ("c25d32c3-1417-4401-99cd-6bf4efbbe959", 0.33, -0.04),
                ("73885d2b-4b70-4270-a790-94d4d024759c", 0.35, -0.06),
                # Theirs are not seen well: those of what is near.
                ("521ccc9b-3bd3-402f-80dd-d709d46846b1", 0.05, -0.03),
                ("bdef71c1-c512-4218-affc-0e3275f9ae7f", 0.16, -0.05),
                ("e51ca918-5679-4594-a788-376e7ac02773", 0.18, -0.05),
                ("66662728-1548-4741-b077-f0eced525b0c", 0.25, -0.06),
                ("07549f7f-2763-43e7-9c35-f9d257d4aa92", 0.32, -0.05),
                ("432d66cf-0a82-4331-a96f-4db3224e26f1", 0.32, -0.05),
                ("c7979908-89ef-4218-a483-2d5178e81ce1", 0.32, -0.05),
                ("e29616f0-096d-4a88-b2d7-102381901b59", 0.32, -0.05),
                ("e4ec6a3a-d729-4a3a-b76d-3e9a8fd4fa75", 0.32, -0.05),
                ("ea7458f4-2622-4eab-9ecb-9ba66b724714", 0.32, -0.05),
            ),
            # The sun at 10:20 UTC there.
            shadows=((21.08, 67.886, -0.11, 1),),
        ),
    ),
    towers=(
        Tower("Esrange weather mast", 101.7, (21.10562, 67.892826, 2.5)),
        Tower("Esrange station mast", 42.6, (21.061114, 67.879308, 2), taper=0.6),
        Tower("Esrange mast by LC1", 31.8, (21.10944, 67.893337, 0.8)),
        Tower("Esrange mast by the station", 21.5, (21.062657, 67.879499, 0.9)),
    ),
    bare=(
        # The dishes, which turn.
        "0bbca69c-a500-44a0-a162-66484944d880",
        "28a285a3-8d40-4288-857c-68b76e5f614b",
        "5e649085-2f8b-4c0c-9ed7-d4105726e934",
        "f9b9f0f8-2ce3-4226-aefa-39c9786d08fe",
        "c7103b40-f35d-4a76-b99c-6e8a90555f16",
        "1b6b1b79-7100-44f1-836e-b639453f57a2",
        "897b3010-4c0b-4005-bae2-0c2f246d6c03",
        "46efc514-3036-419a-b150-7adca77a0353",
        "4eb72533-8a7c-4b66-a678-c1babf866560",
        "ff4e601c-432b-46ef-a5c9-39f705e310b4",
        "75801d62-ff23-48ce-8dff-b216c970f1c7",
        "77a60572-94d1-4b24-8218-9dda991a1e17",
        "897ef90e-b8f9-420b-83e0-f4ccda3aff38",
        "e913fb91-bd38-47c2-9ed2-86bb85d1d71b",
        "d74cd957-804c-409c-8705-a552be38ef0d",
        "e69611c0-c0db-439f-b264-010ad70833e7",
        "553efec5-662f-4f9c-a598-5a4d50b1e834",
        # Newer than the photo: the hall of LC3, a warehouse and its shed.
        "c774ce90-f6c6-4bcf-abf3-a50f5773169b",
        "1e136b47-e5a5-4ede-bdb7-2f7ab0922802",
        "58e6b3db-e6d4-420b-b271-b5387f0a09b4",
        # Newer than the lidar too.
        "aaa84bda-5309-4b54-811c-75d51e5de17c",
        "d892bc0a-bd75-4125-80fc-9901f597f675",
        # Nothing in the photo.
        "72e817cc-de82-47ee-b7b1-c45fb137cac2",
        "7fb140ea-1d0a-4d3e-9127-eebaad07ec75",
        "46d32db3-c170-4068-a5ef-d819bb3decef",
        "3562d874-87ff-44e7-baa6-0728b56580e4",
        "f04c84f4-3fd7-4f2d-b50d-bdb4bb0385de",
        "a98faf36-ede6-48bb-95fc-4aba34d45bc3",
        "f93038e4-f54a-4176-998b-a72b9ef5a64e",
        "02cecfee-3c2e-4c61-ba83-13e325005d8e",
        "fd8e7c7f-bc71-496d-a501-9ab6de2b72ff",
        "b9645a5b-c9a4-4cdf-9ab8-32e207cd429e",
        "1c70f899-0ab1-4caa-838f-0b7b94b7476c",
        "638ea96f-f3f1-48f9-b85d-ebf54f023712",
        "7cce20df-fc41-44d5-a16c-545fc8677301",
        "51975558-f811-4dc2-b862-7d9ce9198e58",
        "a1f44356-d9e6-4b8e-9c17-839b0ea8236f",
        "7ba09785-9734-496e-b871-1f99eedf5ac3",
        "bcb2b535-c5fb-4ecd-871b-4a18e38bb3d2",
        "20613ffc-2552-47bc-9c61-268a78606373",
        "8974d56c-a825-4373-aaeb-e293895fb6b5",
        "fbd335ab-136c-4989-b61e-ed9f63ed96dd",
    ),
    cones=(
        *_ESRANGE_DISHES.cones,
        # The Skylark tower: a roof with six sides, then two drums.
        Cone(
            _SKYLARK,
            (21.1068819, 67.8932679),
            sides=6,
            foot=21.4,
            top=7.4,
            start=4,
            height=20.2,
        ),
        *(
            Cone(
                _SKYLARK,
                (21.1068824, 67.8932638),
                sides=24,
                foot=across,
                top=across,
                start=height - 0.1,
                height=height,
            )
            for across, height in ((7.2, 22.5), (6.4, 31.3))
        ),
    ),
    radomes=(
        Radome(_BIG_RADOME, (21.06234, 67.876534), across=16.4, top=15.5, roof=1.6),
        Radome(
            "Esrange, radome on the roof",
            (21.061404, 67.879436),
            across=5.7,
            top=11,
            roof=5.9,
        ),
        Radome(
            "Esrange, small radome",
            (21.062205, 67.876996),
            across=4.3,
            top=3.7,
            roof=0.5,
        ),
    ),
    models=_ESRANGE_DISHES.models,
    stood=(
        *_ESRANGE_DISHES.stood,
        # Two small radomes that are only in the photo.
        *(Stood(year, 21.050925, 67.88832, 7, 6) for year in (2021, 2022)),
    ),
    moved=((_BIG_RADOME, -2.9, 1.6, 11.8),),
    unmapped_domes=(
        *_ESRANGE_DISHES.feet,
        ("Esrange, radome on the roof", 21.061404, 67.879436, 3.8),
        ("Esrange, small radome", 21.062205, 67.876996, 3.6),
        ("Esrange, west silo", 21.07792, 67.894821, 3.4),
        ("Esrange, east silo", 21.078023, 67.894771, 3.4),
    ),
    fitted=True,
)

VLBA_HANCOCK = Structures(
    lidar="USGS_LPC_CT_River_Lot6_Winnipesaulee_2015_LAS_2017",
    area=None,
    mapped=Box.of_tiles(14, 9827, 4280, 9835, 4287),
    flights=(
        Flight(
            2023,
            Seams("2023_New_Hampshire_Image_Dates", "America/New_York"),
            height_km=5.5,
        ),
        Flight(
            2025,
            day="2025-08-11",
            leans=(("4aa85384-f304-4190-b25c-530fbedcd8e4", 0.07, 0.07),),
            shadows=((-71.98658, 42.9336, -1.56, 0.31),),
        ),
        Flight(
            2021,
            Seams("Seamlines_NH33_2021", "America/New_York"),
            height_km=8,
        ),
        Flight(
            2018,
            Seams("NewHampshire2018Seamlines", "UTC"),
            height_km=5.5,
        ),
    ),
    bare=(
        "75f6ddca-80e9-4942-8540-1d4eb8a14749",  # the dish, which turns
    ),
    models=(
        Model(
            _DSN_34M,
            *_HANCOCK_25M,
            height=None,
            heading=319.5,
            scale=25 / 34,
            tip=82,
            raised=0.7,
        ),
    ),
    stood=(
        *_tipped(2023, _HANCOCK_25M, 25, 13.7, 10.9, 319.5, 82),
        Stood(2025, *_HANCOCK_25M, across=27, height=30),
        *_tipped(2021, _HANCOCK_25M, 25, 13.7, 10.9, 225, 35),
        Stood(2018, *_HANCOCK_25M, across=27, height=30),
        # In the lidar.
        *_tipped(2015, _HANCOCK_25M, 25, 13.7, 10.9, 207, 67),
    ),
    tree_m=36,
    fitted=True,
    hilly=True,
)


class _VlbaDish(NamedTuple):
    models: tuple[Model, ...]
    stood: tuple[Stood, ...]


def _vlba_dish(
    axis: tuple[float, float], poses: dict[int, tuple[float, float]]
) -> _VlbaDish:
    """NASA's dish of 34 m for the one of 25 m of a station of the VLBA. For the photo of
    each year, that of the site first: where it faces and how far it looks down from
    straight up."""
    heading, tip = next(iter(poses.values()))
    model = Model(
        _DSN_34M,
        *axis,
        height=None,
        heading=heading,
        scale=25 / 34,
        tip=tip,
        raised=0.7,
    )
    stood = [
        spot
        for year, (facing, down) in poses.items()
        # Its hinge is 2.1 m before its axis.
        for spot in _tipped(
            year, _behind(*axis, facing, -2.1), 25, 13.7, 10.9, facing, down
        )
    ]
    # In no photo: the passes of the lidar have it in several ways at once.
    return _VlbaDish((model,), (*stood, Stood(0, *axis, across=36, height=32)))


_PIE_TOWN_25M = _vlba_dish(
    (-108.119164, 34.301005),
    {2024: (39, 0), 2022: (20, 2), 2020: (74, 55), 2018: (317, 33)},
)

VLBA_PIE_TOWN = Structures(
    lidar="NM_SouthCentral_B10_2018",
    area=None,
    mapped=Box.of_tiles(14, 6540, 5067, 6544, 5071),
    flights=(
        Flight(
            2024,
            Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=6,
            off_km=0.8,
        ),
        Flight(
            2022,
            Seams("Seamlines_NM35_2022", _NEW_MEXICO),
            height_km=5,
            off_km=0.3,
            cost=0.3,
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("NewMexico2018Seamlines", _NEW_MEXICO),
            height_km=4.5,
            cost=0.6,
        ),
    ),
    models=_PIE_TOWN_25M.models,
    stood=_PIE_TOWN_25M.stood,
    fitted=True,
    hilly=True,
)

_LOS_ALAMOS_25M = _vlba_dish(
    (-106.245592, 35.775121),
    {2024: (220, 14), 2022: (42, 3), 2020: (124, 29), 2018: (53, 25)},
)

VLBA_LOS_ALAMOS = Structures(
    lidar="NM_NorthCentral_B2_2016",
    area=None,
    mapped=Box.of_tiles(14, 6709, 4932, 6717, 4939),
    flights=(
        Flight(
            2024,
            Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=7,
            off_km=0.4,
        ),
        Flight(
            2022,
            Seams("Seamlines_NM35_2022", _NEW_MEXICO),
            height_km=8.5,
            cost=0.3,
        ),
        Flight(
            2020,
            Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO),
            height_km=5.5,
            off_km=0.4,
            cost=0.5,
        ),
        Flight(
            2018, Seams("NewMexico2018Seamlines", _NEW_MEXICO), height_km=4, cost=0.6
        ),
    ),
    bare=(
        "3bc35fd5-9f5f-420f-ad46-bd38301eaea0",  # the dish, which turns
    ),
    models=_LOS_ALAMOS_25M.models,
    stood=_LOS_ALAMOS_25M.stood,
    fitted=True,
    hilly=True,
)

_FORT_DAVIS_25M = _vlba_dish(
    (-103.944824, 30.635025),
    {2024: (105, 42), 2020: (298, 17), 2022: (309, 24)},
)

VLBA_FORT_DAVIS = Structures(
    lidar="TX_WestTexas_B7_2018",
    area=None,
    mapped=Box.of_tiles(14, 6918, 5400, 6926, 5407),
    flights=(
        Flight(
            2024,
            Seams("2024_Texas_Image_Dates", _TEXAS),
            height_km=5,
            off_km=0.2,
        ),
        Flight(
            2020,
            Seams("Seamlines_tx48_2020", _TEXAS),
            height_km=3.5,
            cost=0.3,
        ),
        Flight(
            2022,
            Seams("Texas_2022_Image_Dates", _TEXAS, layer=1),
            height_km=5.5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("TX_2018Seamlines", _TEXAS),
            height_km=7,
            off_km=-0.5,
            cost=0.7,
        ),
    ),
    models=_FORT_DAVIS_25M.models,
    stood=(
        *_FORT_DAVIS_25M.stood,
        Stood(2018, -103.944824, 30.635025, across=27, height=30),
    ),
    fitted=True,
    hilly=True,
)

_BREWSTER_25M = _vlba_dish(
    (-119.683266, 48.131226),
    {2023: (36, 29), 2021: (39, 0), 2017: (171, 27)},
)

VLBA_BREWSTER = Structures(
    lidar="WA_NorthCentral_2_2021",
    area=None,
    mapped=Box.of_tiles(14, 5485, 3807, 5494, 3814),
    flights=(
        Flight(2023, Seams("2023_Washington_Image_Dates", _CALIFORNIA), height_km=6),
        Flight(2021, Seams("Seamlines_WA53_2021", _CALIFORNIA), height_km=6),
        Flight(
            2017,
            Seams("WA2017_Seamlines", _CALIFORNIA),
            height_km=6,
            off_km=-0.8,
        ),
    ),
    models=_BREWSTER_25M.models,
    stood=_BREWSTER_25M.stood,
    fitted=True,
    hilly=True,
)

_NORTH_LIBERTY_25M = _vlba_dish(
    (-91.574135, 41.771413),
    {2023: (163, 49), 2025: (218, 43), 2021: (225, 51), 2019: (45, 5)},
)

VLBA_NORTH_LIBERTY = Structures(
    lidar="IA_Eastern_1_2019",
    area=None,
    mapped=Box.of_tiles(14, 8044, 4386, 8052, 4393),
    flights=(
        Flight(
            2023,
            Seams("2023_Iowa_Image_Dates", _TEXAS),
            height_km=10,
            off_km=-0.4,
        ),
        Flight(2025, Seams("2025_Iowa_Image_Dates", _TEXAS), height_km=7.5),
        Flight(
            2021,
            Seams("Seamlines_IA19_2021", _TEXAS),
            height_km=6.5,
            off_km=0.6,
        ),
        Flight(
            2019,
            Seams("IA_Seamlines2019", _TEXAS),
            height_km=7,
            off_km=0.6,
        ),
    ),
    bare=(
        "f6cfbb1f-6033-4a8c-8cb9-fe4409f5e4ed",  # the dish, which turns
    ),
    models=_NORTH_LIBERTY_25M.models,
    stood=_NORTH_LIBERTY_25M.stood,
    tree_m=34,
    fitted=True,
    hilly=True,
)

_ST_CROIX_25M = _vlba_dish((-64.583628, 17.756582), {2022: (120, 1)})

VLBA_ST_CROIX = Structures(
    lidar="USGS_LPC_PR_PRVI_VI_B2_2018",
    area=None,
    mapped=Box.of_tiles(14, 10501, 6572, 10509, 6579),
    flights=(
        Flight(
            2022,
            day="2022-01-29",
            # The sun at 9:03 there.
            shadows=((-64.583628, 17.756582, -1.63, 1.02),),
        ),
    ),
    bare=(
        "29602f3a-d923-4750-bbeb-14a4db338037",  # the dish, which turns
    ),
    models=_ST_CROIX_25M.models,
    stood=_ST_CROIX_25M.stood,
    fitted=True,
    hilly=True,
)

# Millstone Hill: where the dish of 46 m stands in the photo and its axis, the middle
# of the fixed dish, and the axes of the radar and of a small dish.
_MILLSTONE_46M, _MILLSTONE_46M_AXIS = (
    (-71.4912184, 42.6195929),
    (-71.4912465, 42.6195839),
)
_MILLSTONE_ZENITH = -71.4912709, 42.6190134
_MILLSTONE_RADAR = -71.4909034, 42.6174354
_MILLSTONE_SMALL = -71.4937313, 42.617945

HAYSTACK = Structures(
    lidar="MA_CentralEastern_1_2021",
    area=None,
    mapped=Box.of_tiles(14, 9872, 4308, 9881, 4316),
    flights=(
        Flight(
            2023,
            Seams("2023_Massachusetts_Image_Dates", "America/New_York"),
            height_km=5.5,
        ),
        Flight(
            2025,
            Seams("2025_Massachusetts_Image_Dates", "America/New_York"),
            height_km=8.5,
            off_km=0.8,
        ),
        Flight(
            2021,
            Seams("Seamlines_MA25_2021", "America/New_York"),
            height_km=6,
            off_km=0.8,
        ),
        Flight(
            2018,
            Seams("Massachusetts2018Seamlines", "UTC"),
            height_km=4.5,
            off_km=0.2,
        ),
    ),
    towers=(
        # Between the dish of 46 m and the fixed one.
        Tower(
            "Millstone Hill mast",
            height=28.5,
            foot=(-71.4912526, 42.6193337, 1.8),
        ),
    ),
    cones=(
        Cone(
            "Millstone Hill radar",
            _MILLSTONE_RADAR,
            sides=24,
            foot=7.8,
            top=4.4,
            start=11.9,
            height=20,
        ),
        Cone(
            "Millstone Hill radar",
            _MILLSTONE_RADAR,
            sides=24,
            foot=4.2,
            top=4.2,
            start=20,
            height=25.6,
        ),
        # As wide as its shadow in 2018.
        Cone(
            "Millstone Hill, small dish",
            _MILLSTONE_SMALL,
            sides=12,
            foot=1.5,
            top=1.5,
            start=0.5,
            height=8,
        ),
    ),
    radomes=(
        # The dish of 37 m, and that of Westford: the lidar has the ground under the
        # ball up to where their foot is drawn.
        Radome(
            "Haystack radome",
            (-71.4881596, 42.6232878),
            across=45.6,
            top=47,
            roof=10.2,
        ),
        Radome(
            "Westford radome",
            (-71.4937918, 42.6129381),
            across=28.7,
            top=34.7,
            roof=9.5,
        ),
        Radome(
            "Haystack auxiliary radome",
            (-71.4871949, 42.6227983),
            across=20.4,
            top=17.5,
            roof=0.5,
        ),
    ),
    bare=(
        "671d2307-db85-4148-9c1e-eb6f62bbfdc0",  # the fixed dish
    ),
    models=(
        # Its mount is lower than NASA's.
        Model(
            _DSN_34M,
            *_MILLSTONE_46M,
            height=None,
            heading=60,
            scale=46 / 34,
            raised=-5.5,
        ),
        # So high that its middle is over the ground.
        Model(
            _DSN_34M,
            *_MILLSTONE_ZENITH,
            height=None,
            heading=0,
            scale=2.03,
            alone=True,
            raised=-44.9,
        ),
        # Beside the axis: its hinge is.
        Model(
            _DSN_34M,
            -71.4908875,
            42.6174467,
            height=None,
            heading=46.5,
            scale=25.9 / 34,
            tip=44.5,
            alone=True,
            raised=14.35,
        ),
        # Its rim is further from its axis than NASA's.
        Model(
            _DSN_34M,
            -71.4937472,
            42.6179442,
            height=None,
            heading=266,
            scale=8.8 / 34,
            tip=80,
            alone=True,
            raised=3.5,
        ),
    ),
    stood=(
        Stood(2023, *_MILLSTONE_46M, across=48, height=32),
        Stood(2023, *_MILLSTONE_46M, across=20, height=48),
        Stood(2021, *_MILLSTONE_46M_AXIS, across=54, height=32),
        Stood(2021, *_MILLSTONE_46M_AXIS, across=26, height=48),
        # To the horizon, in the north.
        Stood(2025, *_MILLSTONE_46M_AXIS, across=50, height=45),
        Stood(2018, *_MILLSTONE_46M_AXIS, across=50, height=45),
        *(
            Stood(year, *_MILLSTONE_ZENITH, across=73, height=10)
            for year in (2023, 2025, 2021, 2018)
        ),
        *_tipped(2023, _MILLSTONE_RADAR, 26, 27.4, 7.5, 46.5, 44.5),
        Stood(2025, *_MILLSTONE_RADAR, across=28, height=41),
        Stood(2021, *_MILLSTONE_RADAR, across=28, height=41),
        *_tipped(2018, _MILLSTONE_RADAR, 26, 27.4, 7.5, 200, 85),
        *(
            Stood(year, *_MILLSTONE_SMALL, across=11, height=14)
            for year in (2023, 2025, 2021, 2018)
        ),
    ),
    unmapped_domes=(
        ("Haystack radome", -71.4881596, 42.6232878, 36),
        ("Westford radome", -71.4937918, 42.6129381, 19),
        ("Haystack auxiliary radome", -71.4871949, 42.6227983, 15.4),
        ("Millstone Hill radar", *_MILLSTONE_RADAR, 7.8),
        ("Millstone Hill, small dish", *_MILLSTONE_SMALL, 1.5),
        ("Firepond, dome", -71.49233, 42.6175678, 9.1),
        ("Firepond, west dome", -71.4926535, 42.6175258, 5.8),
    ),
    unmapped_buildings=(
        (
            "Haystack, entrance",
            (
                (-71.4880680, 42.6231198),
                (-71.4880241, 42.6230686),
                (-71.4879350, 42.6231108),
                (-71.4879777, 42.6231584),
            ),
        ),
        (
            "Firepond, tower",
            (
                (-71.4924305, 42.6176013),
                (-71.4922865, 42.6176426),
                (-71.4922181, 42.6175339),
                (-71.4923609, 42.6174926),
            ),
        ),
    ),
    # Without their radomes, domes and towers.
    traced=(
        (
            "b8af0117-6ce5-4454-bbdc-1daa7c92e17b",
            (
                (-71.4887065, 42.6236399),
                (-71.4883256, 42.6238268),
                (-71.4880326, 42.6235034),
                (-71.4880839, 42.6234396),
                (-71.4881596, 42.6234495),
                (-71.4882353, 42.6234396),
                (-71.4883012, 42.6234118),
                (-71.4883500, 42.6233686),
                (-71.4883757, 42.6233156),
                (-71.4883757, 42.6232600),
                (-71.4883500, 42.6232070),
                (-71.4883391, 42.6231504),
                (-71.4882707, 42.6230722),
                (-71.4883623, 42.6230273),
                (-71.4883354, 42.6229976),
                (-71.4882316, 42.6230497),
                (-71.4880949, 42.6228988),
                (-71.4883610, 42.6227677),
                (-71.4884892, 42.6229078),
                (-71.4884111, 42.6229464),
                (-71.4884489, 42.6229878),
                (-71.4885478, 42.6229393),
                (-71.4886235, 42.6230228),
                (-71.4885100, 42.6230794),
                (-71.4885380, 42.6231108),
                (-71.4886540, 42.6230533),
                (-71.4886772, 42.6230794),
                (-71.4888286, 42.6230057),
                (-71.4888970, 42.6230812),
                (-71.4887932, 42.6231324),
                (-71.4888432, 42.6231872),
                (-71.4889446, 42.6231378),
                (-71.4890142, 42.6232141),
                (-71.4888359, 42.6233013),
                (-71.4887993, 42.6233192),
                (-71.4886699, 42.6231764),
                (-71.4885783, 42.6232213),
                (-71.4887419, 42.6234010),
                (-71.4886626, 42.6234396),
                (-71.4885649, 42.6233336),
                (-71.4884343, 42.6233974),
                (-71.4884953, 42.6234648),
                (-71.4885344, 42.6234459),
            ),
        ),
        (
            "16619a48-298f-4934-894b-3b140510bb31",
            (
                (-71.4936038, 42.6132848),
                (-71.4938370, 42.6132327),
                (-71.4937576, 42.6130639),
                (-71.4936160, 42.6129830),
                (-71.4935135, 42.6130073),
                (-71.4936099, 42.6132292),
                (-71.4935769, 42.6132363),
            ),
        ),
        # Firepond.
        (
            "5a407008-9c74-4195-a38a-73ba0651b9e4",
            (
                (-71.4923780, 42.6177648),
                (-71.4922999, 42.6176399),
                (-71.4924305, 42.6176013),
                (-71.4923609, 42.6174926),
                (-71.4922303, 42.6175286),
                (-71.4921986, 42.6174432),
                (-71.4924794, 42.6173588),
                (-71.4925062, 42.6174091),
                (-71.4925538, 42.6173965),
                (-71.4925819, 42.6174513),
                (-71.4925343, 42.6174639),
                (-71.4925734, 42.6174675),
                (-71.4926210, 42.6175600),
                (-71.4926332, 42.6175914),
                (-71.4926600, 42.6176175),
                (-71.4925953, 42.6176364),
                (-71.4926088, 42.6176750),
                (-71.4925257, 42.6176974),
                (-71.4925416, 42.6177271),
                (-71.4924305, 42.6177576),
            ),
        ),
    ),
    tree_m=39,
    fitted=True,
    hilly=True,
)

OAK_RIDGE = Structures(
    lidar="MA_CentralEastern_1_2021",
    area=None,
    mapped=Box.of_tiles(14, 9866, 4319, 9874, 4326),
    flights=(
        Flight(
            2023,
            Seams("2023_Massachusetts_Image_Dates", "America/New_York"),
            height_km=5,
        ),
        Flight(
            2025,
            Seams("2025_Massachusetts_Image_Dates", "America/New_York"),
            height_km=9,
            off_km=1.2,
        ),
        Flight(
            2021,
            Seams("Seamlines_MA25_2021", "America/New_York"),
            height_km=6.5,
            off_km=0.4,
        ),
        Flight(
            2018,
            Seams("Massachusetts2018Seamlines", "UTC"),
            height_km=5,
        ),
    ),
    bare=(
        "8c5868a3-9788-44a9-bd3b-fc82babc28cc",  # grass in the photo and the lidar
        "db71ac8a-b715-422a-8209-14eb98a77375",  # the same
    ),
    cones=(
        # The Wyeth reflector of 1.5 m turns with its round house, whose roof is flat.
        Cone(
            "Oak Ridge 1.5 m",
            (-71.5576547, 42.5053619),
            sides=24,
            foot=17.5,
            top=17.5,
            start=11.6,
            height=11.7,
        ),
    ),
    unmapped_domes=(
        ("Oak Ridge 1.5 m", -71.5576547, 42.5053619, 17.5),
        ("Oak Ridge, small dome", -71.5577496, 42.5057721, 6.5),
    ),
    unmapped_buildings=(
        (
            "Oak Ridge, house of the small dome",
            (
                (-71.5577900, 42.5057461),
                (-71.5577023, 42.5057461),
                (-71.5577023, 42.5058081),
                (-71.5577900, 42.5058081),
            ),
        ),
    ),
    traced=(
        (
            "d1e88e49-c05f-496c-9d38-c754f8466fe7",
            (
                (-71.5577705, 42.5054443),
                (-71.5575451, 42.5054443),
                (-71.5575451, 42.5054012),
                (-71.5574513, 42.5054012),
                (-71.5574513, 42.5053248),
                (-71.5575451, 42.5053248),
                (-71.5575451, 42.5052799),
                (-71.5577705, 42.5052799),
            ),
        ),
    ),
    # Three buildings by the domes with crowns over them.
    wooded=(
        Box.over(16, -71.55675, 42.50493, -71.55668, 42.50498),
        Box.over(16, -71.55659, 42.50563, -71.55651, 42.50568),
        Box.over(16, -71.55801, 42.50583, -71.55793, 42.50588),
    ),
    tree_m=38,
    fitted=True,
    hilly=True,
)

_PARI = (
    ((-82.8719198, 35.2001183), 26, 21.2, 0, 0),
    ((-82.8755656, 35.1989047), 26, 20.2, 0, 0),
)
_PARI_DISHES = _dishes("PARI", 2025, 2017, _PARI)

PARI = Structures(
    lidar="NC_Phase5_Transylvania_2017",
    area=None,
    mapped=Box.of_tiles(14, 8836, 4984, 8844, 4991),
    flights=(
        Flight(
            2025,
            Seams("2025_North_Carolina_Image_Dates", _VIRGINIA),
            height_km=9,
        ),
        Flight(2022, Seams("Seamlines_nc37_2022", _VIRGINIA), height_km=4),
        Flight(
            2020,
            Seams("2020_North_Carolina_Image_Dates", _VIRGINIA),
            height_km=8.5,
        ),
        Flight(2018, Seams("NorthCarolina2018Seamlines", "UTC"), height_km=4.5),
    ),
    bare=(
        "95edfd6c-04b5-4621-8435-ad863b888d5f",  # the west dish, which turns
    ),
    cones=_PARI_DISHES.cones,
    models=_PARI_DISHES.models,
    stood=(
        *_PARI_DISHES.stood,
        *_in_other_years(
            _PARI,
            {
                2022: ((0, 0), (0, 0)),
                2020: ((0, 0), (0, 0)),
                2018: ((230, 60), (0, 0)),
            },
        ),
    ),
    unmapped_domes=_PARI_DISHES.feet,
    tree_m=35,
    fitted=True,
    hilly=True,
)

_MOREHEAD = (((-83.4388703, 38.1918785), 21.3, 14.6, 0, 0),)
_MOREHEAD_DISH = _dishes("Morehead", 2024, 0, _MOREHEAD)
_MOREHEAD_SMALL = -83.438658, 38.191343

MOREHEAD_21M = Structures(
    lidar="KY_FullState",
    area=None,
    mapped=Box.of_tiles(14, 8785, 4712, 8793, 4719),
    flights=(
        Flight(2024, Seams("2024_Kentucky_Image_Dates", _VIRGINIA), height_km=10),
        Flight(2022, Seams("Seamlines_ky21_2022", _VIRGINIA), height_km=4.5),
        Flight(2020, Seams("2020_Kentucky_Image_Dates", _VIRGINIA), height_km=9),
        Flight(
            2018,
            Seams("Kentucky2018Seamlines", _VIRGINIA),
            height_km=6,
            off_km=1.2,
        ),
    ),
    cones=_MOREHEAD_DISH.cones,
    models=(
        *_MOREHEAD_DISH.models,
        # Newer than the lidar. Its mount is lower than NASA's.
        Model(
            _DSN_34M,
            *_MOREHEAD_SMALL,
            height=None,
            heading=0,
            scale=13.2 / 34,
            raised=-4,
        ),
    ),
    stood=(
        *_MOREHEAD_DISH.stood,
        *_in_other_years(_MOREHEAD, {2022: ((0, 0),), 2020: ((0, 0),)}),
        Stood(2018, *_MOREHEAD[0][0], across=26, height=27),
        Stood(2024, *_MOREHEAD_SMALL, across=15, height=8),
    ),
    unmapped_domes=_MOREHEAD_DISH.feet,
    tree_m=39,
    fitted=True,
    hilly=True,
)

# From north to south.
_WHITE_SANDS = (
    ((-106.608537, 32.501014), 18.3, 12.3, 248, 83),
    ((-106.608546, 32.500737), 18.3, 12.3, 95, 65),
    ((-106.608541, 32.500463), 18.3, 12.3, 0, 0),
    ((-106.608545, 32.500271), 10.6, 8, 0, 0),
    ((-106.608554, 32.499503), 18.3, 13.8, 0, 0),
)
_WHITE_SANDS_DISHES = _dishes("White Sands", 2024, 2018, _WHITE_SANDS)

WHITE_SANDS_GROUND_TERMINAL = Structures(
    lidar="NM_SouthCentral_B6_2018",
    area=None,
    mapped=Box.of_tiles(14, 6676, 5230, 6684, 5237),
    flights=(
        Flight(2024, Seams("2024_New_Mexico_Image_Dates", _NEW_MEXICO), height_km=6.5),
        Flight(2022, Seams("Seamlines_NM35_2022", _NEW_MEXICO), height_km=7),
        Flight(2020, Seams("2020_New_Mexico_Image_Dates", _NEW_MEXICO), height_km=7),
        Flight(2019, Seams("NewMexico2018Seamlines", _TEXAS), height_km=5.5),
    ),
    bare=(
        # Four of the dishes, which turn.
        "6eaea7f9-f64e-400f-95da-71348745b3a6",
        "51243711-37d5-44b2-8884-420bb3939598",
        "1130bc03-6f93-45ec-b4a1-33fa50f5e53f",
        "e7de5125-d652-47d5-8d1b-fe1729b76401",
    ),
    cones=_WHITE_SANDS_DISHES.cones,
    models=_WHITE_SANDS_DISHES.models,
    stood=(
        *_WHITE_SANDS_DISHES.stood,
        *_in_other_years(
            _WHITE_SANDS,
            {
                2022: ((90, 5), (90, 62), (130, 50), (130, 50), (180, 60)),
                2020: ((255, 75), (88, 80), (118, 88), (265, 78), (165, 60)),
                2019: ((258, 88), (100, 65), (258, 88), (250, 85), (180, 32)),
            },
        ),
    ),
    unmapped_domes=_WHITE_SANDS_DISHES.feet,
    fitted=True,
)

PIC_DU_MIDI = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16392, 4280, 16401, 4287),
    flights=(
        Flight(
            2025,
            day="2025-06-18",
            # Its buildings do not say it.
            leans=(
                ("BATIMENT0000002275163770", -0.01, 0.01),  # Bernard Lyot
                ("BATIMENT0000000042397053", 0.04, 0.05),
                ("BATIMENT0000000042397051", 0.04, 0.02),
            ),
            # The sun at 17:00 UTC there.
            shadows=((0.1416, 42.9367, 1.983, -0.285),),
        ),
    ),
    unmapped_domes=(
        ("Pic du Midi, north dome", 0.141513, 42.936798, 5.5),
        ("Pic du Midi, west dome", 0.141589, 42.936654, 8.3),
        ("Pic du Midi, dome by the wall", 0.14175, 42.936675, 5),
        ("Pic du Midi, dome by the hall", 0.141681, 42.936562, 4.8),
        ("Pic du Midi, middle dome", 0.142344, 42.936398, 5.4),
        ("Pic du Midi, south dome", 0.142624, 42.936249, 7.8),
    ),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
)

HAUTE_PROVENCE = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16899, 4189, 16908, 4196),
    flights=(Flight(2024, day="2024-07-09"),),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.25,
)

NANCAY = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16579, 3875, 16588, 3883),
    flights=(
        Flight(
            2023,
            day="2023-07-19",
            # The sun at 08:30 UTC there.
            shadows=((2.1972, 47.3708, -1.126, 0.281),),
        ),
    ),
    # The mirror that tilts: the lidar has only pieces of it.
    bare=("4e8175ad-d73c-4f0c-be5e-629eef5e3314",),
    bdtopo=True,
    fitted=True,
    domes=True,
    domes_km=0.25,
)

CALERN = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17009, 4206, 17018, 4212),
    flights=(Flight(2023, day="2023-07-10"),),
    unmapped_domes=(("Calern, west twin", 6.922932, 43.7537, 5.5),),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
)

_NOEMA_DISHES = _dishes(
    "NOEMA",
    2025,
    2021,
    (
        *(
            (place, 15, 7.7, 35, 44)
            for place in (
                (5.906617, 44.634895),
                (5.906639, 44.634607),
                (5.906655, 44.634319),
                (5.906686, 44.633816),
                (5.905514, 44.63386),
                (5.905906, 44.633798),
                (5.906202, 44.633749),
                (5.907089, 44.633609),
                (5.907679, 44.633515),
            )
        ),
        # Tipped to the horizon.
        ((5.906667, 44.634031), 15, 7.7, 0, 85),
    ),
)

NOEMA = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16917, 4125, 16926, 4132),
    flights=(
        Flight(
            2025,
            day="2025-06-11",
            # The hall, for the dishes too.
            leans=(("BATIMENT0000000075688843", -0.16, -0.175),),
            # The sun at 11:15 UTC there.
            shadows=((5.9079, 44.6339, -0.091, 0.393),),
        ),
    ),
    cones=_NOEMA_DISHES.cones,
    models=_NOEMA_DISHES.models,
    stood=_NOEMA_DISHES.stood,
    unmapped_domes=_NOEMA_DISHES.feet,
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
)


def _cut(
    name: str,
    first: tuple[tuple[float, float], tuple[float, float]],
    last: tuple[tuple[float, float], tuple[float, float]],
    shares: tuple[float, ...],
) -> tuple[tuple[str, tuple[tuple[float, float], ...]], ...]:
    """A building between two sides of two corners each, cut at some ``shares`` of the
    way: one outline has one foot, and few heights."""

    def side(share: float) -> list[tuple[float, float]]:
        return [
            (a + share * (x - a), b + share * (y - b))
            for (a, b), (x, y) in zip(first, last, strict=True)
        ]

    return tuple(
        (f"{name} {number}", (*side(start), *reversed(side(end))))
        for number, (start, end) in enumerate(pairwise(shares), 1)
    )


BRORFELDE = Structures(
    lidar="dhm_dk",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17440, 3125, 17451, 3132),
    flights=(
        Flight(
            2026,
            day="2026-04-09",
            leans=(
                ("Schmidt telescope 4", 0.32, -0.12),
                ("e496d485-d788-4bf2-9ed8-c291d74c7360", 0.38, -0.13),
            ),
            # The sun at 12:40 UTC there.
            shadows=((11.6645, 55.6246, 0.57, 1.08),),
        ),
    ),
    bare=(
        "d0520be6-1af9-4ac7-bc5e-51f48d550016",  # the Schmidt telescope, drawn below
    ),
    unmapped_domes=(("Large dome", 11.665182, 55.624686, 8.8),),
    unmapped_buildings=(
        # Its round roof, in steps.
        *_cut(
            "Schmidt telescope",
            ((11.6638309, 55.6245731), (11.6639676, 55.6245699)),
            ((11.6638277, 55.624463), (11.66396, 55.62446)),
            (0, 0.08, 0.18, 0.32, 0.68, 0.82, 0.92, 1),
        ),
        *_cut(
            "East porch",
            ((11.6639676, 55.624548), (11.6640131, 55.624547)),
            ((11.6639632, 55.6244894), (11.6640077, 55.6244881)),
            (0, 1),
        ),
    ),
    fitted=True,
    domes=True,
    domes_km=0.25,
    hilly=True,
)

# Where their axes are in the photo.
_ATA_PLACES = (
    (-121.471938, 40.816847),
    (-121.471862, 40.817042),
    (-121.471815, 40.816443),
    (-121.471775, 40.817152),
    (-121.471632, 40.817287),
    (-121.471522, 40.816308),
    (-121.471520, 40.817059),
    (-121.471517, 40.817339),
    (-121.471512, 40.816125),
    (-121.471318, 40.816729),
    (-121.471222, 40.817346),
    (-121.471164, 40.816133),
    (-121.471028, 40.816727),
    (-121.470995, 40.817795),
    (-121.470992, 40.816036),
    (-121.470899, 40.817731),
    (-121.470849, 40.817329),
    (-121.470717, 40.816002),
    (-121.470712, 40.817840),
    (-121.470711, 40.817445),
    (-121.470674, 40.818316),
    (-121.470623, 40.816577),
    (-121.470567, 40.818380),
    (-121.470493, 40.817103),
    (-121.470440, 40.817351),
    (-121.470410, 40.818350),
    (-121.470399, 40.817940),
    (-121.470335, 40.818138),
    (-121.470085, 40.818175),
    (-121.470073, 40.818560),
    (-121.470028, 40.816910),
    (-121.469925, 40.818326),
    (-121.469851, 40.817737),
    (-121.469821, 40.816936),
    (-121.469793, 40.818324),
    (-121.469543, 40.818003),
    (-121.469006, 40.817970),
    (-121.468973, 40.818088),
    (-121.468888, 40.818247),
    (-121.468812, 40.818093),
    (-121.468685, 40.818019),
)
# All face as in the photo, but the first, which looks along the ground.
_ATA_DISHES = _dishes(
    "Allen Telescope Array",
    2024,
    2022,
    (
        ((-121.470987, 40.817689), 6.4, 4.9, 267, 90),
        *((place, 6.4, 4.1, 186, 72) for place in _ATA_PLACES),
    ),
)

ALLEN_TELESCOPE_ARRAY = Structures(
    lidar="CA_NorthernCA_4_B22",
    area=None,
    mapped=Box.of_tiles(14, 5323, 4473, 5331, 4480),
    flights=(
        Flight(2024, Seams("2024_California_Image_Dates", _CALIFORNIA), height_km=6.5),
        Flight(2022, Seams("Seamlines_ca06_2022", _CALIFORNIA), height_km=4, cost=0.3),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=8.5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=5,
            cost=0.6,
        ),
    ),
    cones=_ATA_DISHES.cones,
    models=_ATA_DISHES.models,
    stood=(
        *_ATA_DISHES.stood,
        *(
            Stood(year, model.lon, model.lat, across=10, height=9)
            for year in (2020, 2018)
            for model in _ATA_DISHES.models
        ),
    ),
    unmapped_domes=_ATA_DISHES.feet,
    fitted=True,
    hilly=True,
)

_HANFORD_L = "83c53063-8330-4831-bddf-59f53c3fd4a1"
_LIVINGSTON_L = "85077efd-f2fe-4658-b024-b5892434e34a"
_ARM_PARTS = tuple(part / 24 for part in range(25))

LIGO_HANFORD = Structures(
    lidar="WA_ColumbiaValley_3_2018",
    area=None,
    mapped=Box.of_tiles(14, 5508, 3958, 5517, 3967),
    flights=(
        Flight(2023, Seams("2023_Washington_Image_Dates", _CALIFORNIA), height_km=5),
        Flight(
            2021,
            Seams("Seamlines_WA53_2021", _CALIFORNIA),
            height_km=6,
            off_km=0.4,
            cost=0.3,
        ),
        Flight(
            2019,
            Seams("2019_Washington_Image_Dates2", _CALIFORNIA),
            height_km=4.5,
            cost=0.5,
        ),
        Flight(2017, Seams("WA2017_Seamlines", _CALIFORNIA), height_km=3.3, cost=0.6),
    ),
    # On the map one outline has the arms and all their stations.
    traced=(
        (
            _HANFORD_L,
            (
                (-119.408226, 46.454895),
                (-119.408358, 46.455021),
                (-119.408040, 46.455181),
                (-119.408277, 46.455404),
                (-119.408080, 46.455503),
                (-119.408069, 46.45553),
                (-119.407994, 46.455539),
                (-119.407852, 46.455406),
                (-119.407559, 46.455553),
                (-119.407097, 46.455119),
                (-119.406663, 46.455338),
                (-119.406453, 46.45514),
                (-119.406605, 46.455063),
                (-119.406718, 46.455169),
                (-119.407444, 46.454803),
                (-119.407719, 46.455061),
                (-119.408156, 46.454841),
                (-119.408226, 46.454867),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "North end",
            (
                (-119.438167, 46.484143),
                (-119.438222, 46.484116),
                (-119.438428, 46.484316),
                (-119.438170, 46.484442),
                (-119.437964, 46.484242),
                (-119.438119, 46.484167),
                (-119.438130, 46.484142),
            ),
        ),
        (
            "North middle",
            (
                (-119.423204, 46.469916),
                (-119.423192, 46.469941),
                (-119.423154, 46.46994),
                (-119.423002, 46.470014),
                (-119.422868, 46.469884),
                (-119.422926, 46.469856),
                (-119.422864, 46.469796),
                (-119.422955, 46.469752),
                (-119.422966, 46.469727),
                (-119.423005, 46.469727),
                (-119.423051, 46.469705),
                (-119.423247, 46.469895),
            ),
        ),
        (
            "South middle",
            (
                (-119.429069, 46.444446),
                (-119.428813, 46.444586),
                (-119.428776, 46.444554),
                (-119.428737, 46.444547),
                (-119.428737, 46.44452),
                (-119.428621, 46.444419),
                (-119.428882, 46.444276),
                (-119.429006, 46.444384),
                (-119.429046, 46.444392),
            ),
        ),
        (
            "South end",
            (
                (-119.449661, 46.434078),
                (-119.449623, 46.434071),
                (-119.449624, 46.434045),
                (-119.449503, 46.43394),
                (-119.449786, 46.433786),
                (-119.449979, 46.433954),
                (-119.449696, 46.434108),
            ),
        ),
        *_cut(
            "North arm",
            ((-119.4080551, 46.4554997), (-119.4080087, 46.4555229)),
            ((-119.4230298, 46.4697352), (-119.4229833, 46.4697584)),
            _ARM_PARTS,
        ),
        *_cut(
            "North arm, outer",
            ((-119.4232058, 46.4699025), (-119.4231593, 46.4699257)),
            ((-119.4381881, 46.4841453), (-119.4381416, 46.4841685)),
            _ARM_PARTS,
        ),
        *_cut(
            "South arm",
            ((-119.4081732, 46.4548608), (-119.4082071, 46.4548928)),
            ((-119.4287618, 46.4445182), (-119.4287956, 46.4445502)),
            _ARM_PARTS,
        ),
        *_cut(
            "South arm, outer",
            ((-119.4290041, 46.4443965), (-119.4290379, 46.4444284)),
            ((-119.4496348, 46.4340327), (-119.4496686, 46.4340646)),
            _ARM_PARTS,
        ),
    ),
    # Past the lidar, as the rest of the arm and the other end.
    heights=(
        ("South end", 11),
        *((f"South arm, outer {number}", 2.6) for number in range(12, 25)),
    ),
    fitted=True,
)

LIGO_LIVINGSTON = Structures(
    lidar="USGS_LPC_LA_Amite_2018_LAS_2019",
    area=None,
    mapped=Box.of_tiles(14, 8115, 5408, 8124, 5415),
    flights=(
        Flight(
            2025,
            Seams("2025_Louisiana_Image_Dates", _TEXAS),
            height_km=4.5,
            off_km=-0.4,
        ),
        Flight(
            2023,
            Seams("2023_Louisiana_Image_Dates", _TEXAS),
            height_km=5,
            off_km=-0.8,
            cost=0.3,
        ),
        Flight(
            2021,
            Seams("Seamlines_LA22_2021", _TEXAS),
            height_km=3.5,
            off_km=-0.4,
            cost=0.5,
        ),
    ),
    # On the map one outline has the arms and all their stations.
    traced=(
        (
            _LIVINGSTON_L,
            (
                (-90.774747, 30.562793),
                (-90.774509, 30.562862),
                (-90.774606, 30.563138),
                (-90.774081, 30.563276),
                (-90.774199, 30.563609),
                (-90.773925, 30.563681),
                (-90.773885, 30.563567),
                (-90.774006, 30.563535),
                (-90.773928, 30.563316),
                (-90.773865, 30.563333),
                (-90.773733, 30.562961),
                (-90.774144, 30.562853),
                (-90.774010, 30.562476),
                (-90.774076, 30.562458),
                (-90.774095, 30.562436),
                (-90.774125, 30.562446),
                (-90.774217, 30.562421),
                (-90.774330, 30.562741),
                (-90.774694, 30.562645),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "South end",
            (
                (-90.761635, 30.528648),
                (-90.761616, 30.528683),
                (-90.761577, 30.528663),
                (-90.761423, 30.528706),
                (-90.761342, 30.52849),
                (-90.761631, 30.52841),
                (-90.761711, 30.528626),
            ),
        ),
        (
            "West end",
            (
                (-90.813926, 30.552078),
                (-90.813863, 30.55209),
                (-90.813810, 30.551969),
                (-90.813784, 30.551953),
                (-90.813792, 30.551901),
                (-90.814063, 30.551823),
                (-90.814145, 30.552049),
                (-90.813940, 30.552106),
            ),
        ),
        *_cut(
            "West arm",
            ((-90.7747074, 30.562761), (-90.7747214, 30.5627986)),
            ((-90.8138108, 30.5519345), (-90.8138248, 30.5519721)),
            tuple(part / 48 for part in range(49)),
        ),
        *_cut(
            "South arm",
            ((-90.7740596, 30.562486), (-90.7741034, 30.562474)),
            ((-90.7615899, 30.5286576), (-90.7616336, 30.5286456)),
            tuple(part / 48 for part in range(49)),
        ),
    ),
    tree_m=34,
    fitted=True,
    # Woods were felled after the lidar: the grass there is at 0.02 to 0.08, dark pines
    # at 0.06 and more.
    alive=0.08,
)

ALLEGHENY = Structures(
    lidar="PA_WesternPA_2_2019",
    area=None,
    mapped=Box.of_tiles(14, 9098, 4505, 9102, 4508),
    flights=(
        Flight(2022, Seams("Seamlines_pa42_2022", _VIRGINIA), height_km=5.5),
        Flight(2019, Seams("PA_Seamlines2019", _VIRGINIA), height_km=8),
        Flight(2017, Seams("PA2017_Seamlines", "UTC"), height_km=6),
    ),
    unmapped_domes=(
        ("Allegheny, Thaw refractor", -80.020843, 40.48253, 18.6),
        ("Allegheny, north dome", -80.020475, 40.482715, 10),
        ("Allegheny, south dome", -80.020464, 40.482477, 8.2),
    ),
    fitted=True,
    hilly=True,
)

HARVARD_COLLEGE_OBSERVATORY = Structures(
    lidar="MA_CentralEastern_1_2021",
    area=None,
    mapped=Box.of_tiles(14, 9908, 4332, 9911, 4336),
    flights=(
        Flight(
            2023,
            Seams("2023_Massachusetts_Image_Dates", _VIRGINIA),
            height_km=4.5,
            off_km=-0.2,
        ),
        Flight(
            2025,
            Seams("2025_Massachusetts_Image_Dates", _VIRGINIA),
            height_km=9,
            off_km=-0.2,
        ),
        Flight(2021, Seams("Seamlines_MA25_2021", _VIRGINIA), height_km=8, off_km=0.4),
        Flight(
            2018, Seams("Massachusetts2018Seamlines", "UTC"), height_km=4.5, off_km=0.2
        ),
    ),
    unmapped_domes=(
        ("Harvard Great Refractor", -71.128363, 42.381467, 9.6),
        ("Harvard, south dome", -71.128042, 42.381364, 4.3),
        ("CfA 1.2 m", -71.128533, 42.381669, 4.8),
    ),
    # A hut under a crown.
    wooded=(Box.over(16, -71.12845, 42.38122, -71.12835, 42.38126),),
    fitted=True,
)

MAUNA_LOA = Structures(
    lidar="HI_Hawaii_Island_2017",
    area=None,
    mapped=Box.of_tiles(14, 2219, 6410, 2226, 6417),
    flights=(
        Flight(
            2022,
            day="2022-01-06",
            # The sun at 20:55 UTC there.
            shadows=((-155.5763, 19.5358, -0.544, 0.956),),
        ),
    ),
    unmapped_domes=(
        ("Mauna Loa Solar Observatory", -155.576585, 19.535511, 6),
        ("Mauna Loa Solar Observatory, south dome", -155.576584, 19.535448, 3.8),
        ("Ground Winds dome", -155.575996, 19.536427, 3.6),
    ),
    moved=(
        ("0d528d77-7222-4727-a341-cefd0cf58380", 3.7, 0.1, 5.5),  # the solar dome
    ),
    traced=(
        # The tent of AMiBA, without its yard.
        (
            "3f997a26-8793-4de1-8a6a-1d15fa050080",
            (
                (-155.575344, 19.536221),
                (-155.575322, 19.536253),
                (-155.575275, 19.536275),
                (-155.575217, 19.536267),
                (-155.575179, 19.536244),
                (-155.575173, 19.536165),
                (-155.575227, 19.536142),
                (-155.575265, 19.536133),
                (-155.57533, 19.536133),
            ),
        ),
    ),
    fitted=True,
    hilly=True,
)

# Of 20 and of 12 m, both parked straight up.
_KOKEE_DISHES = _dishes(
    "Kokee Park",
    2022,
    0,
    (
        ((-159.665079, 22.126605), 20.9, 15, 0, 0),
        ((-159.664896, 22.126419), 12.7, 7.7, 0, 0),
    ),
)

KOKEE_PARK = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 1847, 6174, 1854, 6181),
    flights=(
        Flight(
            2022,
            day="2022-12-04",
            # From above: no wall shows.
            leans=(("Kokee Park, operations building", 0, 0),),
            # The sun at 21:00 UTC there.
            shadows=((-159.6651, 22.1265, -0.539, 1.037),),
        ),
    ),
    bare=(
        "57fba604-3481-4cfe-9a0f-9ff19240b5c9",  # the dish of 20 m, which turns
        "0cd6cc02-7497-4710-b603-8efb6603dbe3",  # the pad of a dish that is gone
        "01b2608b-d3aa-49c9-8453-c07ed2fb8d3d",  # the same
    ),
    cones=_KOKEE_DISHES.cones,
    models=_KOKEE_DISHES.models,
    stood=_KOKEE_DISHES.stood,
    unmapped_domes=_KOKEE_DISHES.feet,
    unmapped_buildings=(
        (
            "Kokee Park, operations building",
            (
                (-159.664869, 22.126913),
                (-159.664624, 22.12689),
                (-159.66463, 22.126775),
                (-159.664708, 22.126778),
                (-159.664718, 22.126672),
                (-159.664896, 22.126689),
            ),
        ),
        (
            "Kokee Park, shed",
            (
                (-159.665294, 22.126408),
                (-159.665224, 22.126428),
                (-159.665197, 22.126364),
                (-159.665266, 22.126341),
            ),
        ),
    ),
    hilly=True,
)

TELESCOPE_ARRAY = Structures(
    lidar="UT_WestEast_7_B22",
    area=None,
    mapped=Box.of_tiles(14, 6085, 4597, 6126, 4626),
    flights=(
        Flight(2024, Seams("2024_Utah_Image_Dates", _NEW_MEXICO), height_km=7),
        Flight(2021, Seams("Seamlines_UT49_2021", _NEW_MEXICO), height_km=5.5),
        Flight(2018, Seams("Utah2018Seamlines", _NEW_MEXICO), height_km=6),
        Flight(2016, Seams("Utah2016Seamlines", _NEW_MEXICO), height_km=4),
    ),
    bare=(
        "bda8ce83-b751-4ce4-8bfc-5f87c354df37",  # a slab
    ),
    older_lidar="UT_StatewideCenSouth_3_2020",
    fitted=True,
    hilly=True,
)

PARIS_OBSERVATORY = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16595, 3745, 16598, 3748),
    flights=(Flight(2024, day="2024-08-22"),),
    unmapped_domes=(
        ("Paris Observatory, Arago dome", 2.336775, 48.83637, 12.5),
        ("Paris Observatory, middle dome", 2.336524, 48.836519, 5.1),
        ("Paris Observatory, dome of the offices", 2.335314, 48.834998, 6),
        ("Paris Observatory, north twin", 2.335971, 48.835624, 6.1),
        ("Paris Observatory, south twin", 2.336108, 48.835555, 6.1),
    ),
    bdtopo=True,
    fitted=True,
    domes=True,
)

MEUDON_OBSERVATORY = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16585, 3748, 16588, 3751),
    flights=(Flight(2024, day="2024-08-22"),),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
)

NICE_OBSERVATORY = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17046, 4209, 17050, 4213),
    flights=(Flight(2023, day="2023-06-26"),),
    # A round terrace.
    bare=("4a317e6b-ff32-4543-a29d-469697ac883d",),
    unmapped_domes=(
        ("Nice, great dome", 7.299065, 43.727433, 24),
        ("Nice, dome in the town", 7.302218, 43.722294, 7.7),
    ),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.33,
)

_AUSSAGUEL_DISHES = _dishes(
    "Aussaguel",
    2025,
    2022,
    (
        ((1.497, 43.428195), 14, 7.2, 176, 53),
        ((1.49731, 43.428177), 14, 7.2, 166, 52),
        ((1.49751, 43.428334), 13.2, 7.2, 144, 57),
        ((1.497211, 43.429277), 13.3, 7.2, 152, 54),
        ((1.497855, 43.429261), 13.4, 7.6, 150, 55),
        ((1.496726, 43.42804), 6.7, 3.6, 239, 53),
        ((1.496925, 43.428028), 7.8, 4.1, 142, 63),
        ((1.497162, 43.428), 7.4, 4.3, 226, 58),
    ),
)

AUSSAGUEL = Structures(
    lidar="LHD_FXX",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16515, 4235, 16524, 4242),
    flights=(Flight(2025, day="2025-06-16"),),
    bare=(
        # The dishes.
        "7048c46e-f61c-42b9-b281-0e41c971e282",
        "c9ad1e30-8654-4b77-9971-691fbe0c0b14",
        "df83e0ff-d577-4c97-badb-2eebff4f4030",
        "d8a9ea20-1664-4609-b32b-c83c8a97950e",
        "dea5d360-3892-499e-b7d8-0e1c46846959",
        # A low ring of a wall, and boxes under trees.
        "BATIMENT0000000347634829",
        "253cefc2-a0f8-48a1-8ebc-79b839417b7a",
        "e5ef6918-3499-4148-9418-35f3b3054aa1",
    ),
    cones=_AUSSAGUEL_DISHES.cones,
    radomes=(
        Radome(
            "8fb513c2-8d02-4142-af20-08a32645d463",
            (1.498014, 43.427238),
            across=8,
            top=8.1,
            roof=0.5,
        ),
        Radome(
            "6ff4629f-b11a-483b-acb3-23bdd94e20bc",
            (1.499053, 43.42798),
            across=8,
            top=8,
            roof=0.5,
        ),
        Radome(
            "Aussaguel, east radome",
            (1.498833, 43.427558),
            across=8,
            top=8.1,
            roof=0.5,
        ),
        # Newer than the heights: their size is that of the photo.
        Radome(
            "Aussaguel, south radome",
            (1.498613, 43.427138),
            across=8,
            top=8.1,
            roof=0.5,
        ),
        Radome(
            "Aussaguel, small radome",
            (1.497546, 43.427523),
            across=5.6,
            top=9.4,
            roof=4,
        ),
    ),
    models=_AUSSAGUEL_DISHES.models,
    stood=(
        *_AUSSAGUEL_DISHES.stood,
        # What stood in the place of two radomes.
        Stood(2022, 1.497551, 43.427526, 9, 10),
        Stood(2022, 1.498605, 43.427138, 9, 10),
    ),
    unmapped_domes=(
        *_AUSSAGUEL_DISHES.feet,
        ("Aussaguel, small radome", 1.497546, 43.427523, 3.5),
        ("Aussaguel, east radome", 1.498833, 43.427558, 3.5),
        ("Aussaguel, south radome", 1.498613, 43.427138, 3.5),
    ),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.25,
)

LES_MAKES = Structures(
    lidar="LHD_REU",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 21423, 10118, 21431, 10125),
    flights=(Flight(2025, day="2025-08-27"),),
    # Two domes that the map has square.
    moved=(
        ("f5c02655-0723-4b27-9e4d-7efba2d40773", 0.7, -2.2, 3.6),
        ("635b5acc-8007-4e06-9449-77bc669b8956", 0.6, -0.6, 3.8),
    ),
    unmapped_domes=(
        ("Les Makes, west dome", 55.409685, -21.199076, 3.7),
        ("Les Makes, east dome", 55.409819, -21.199072, 3.5),
    ),
    bdtopo=True,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.25,
)


WENDELSTEIN = Structures(
    lidar="laser_by",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17472, 3846, 17482, 3853),
    flights=(
        Flight(
            2024,
            day="2024-06-18",
            # The sun at 07:45 UTC there: the ridge is too steep to say it.
            shadows=((12.0125, 47.7036, -1.074, 0.223),),
        ),
    ),
    # The great dome and the next, whose outlines are off.
    moved=(
        ("574773cc-3836-4a8c-bf65-1a762dd21756", -0.4, -2, 8),
        ("ae3980d1-8188-40bf-a675-40edcc4c5dd3", -0.2, -2.3, 6),
    ),
    unmapped_domes=(("Wendelstein, small dome", 12.012733, 47.703607, 3.1),),
    fitted=True,
    hilly=True,
    domes=True,
)

_WETTZELL_DISHES = _dishes(
    "Wettzell",
    2026,
    2020,
    (
        ((12.877454, 49.145016), 20, 12.7, 27, 51),
        ((12.877712, 49.14391), 13.2, 11.8, 95, 77),
        ((12.878291, 49.143412), 13.2, 11.8, 93, 79),
        ((12.876641, 49.14498), 5.4, 6, 123, 51),
    ),
)

WETTZELL = Structures(
    lidar="laser_by",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17551, 3715, 17560, 3722),
    flights=(Flight(2026, day="2026-05-02"),),
    cones=_WETTZELL_DISHES.cones,
    models=_WETTZELL_DISHES.models,
    stood=_WETTZELL_DISHES.stood,
    unmapped_domes=_WETTZELL_DISHES.feet,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.25,
)

_WEILHEIM_DISHES = _dishes(
    "Weilheim",
    2024,
    2020,
    (
        ((11.078197, 47.881175), 30, 18, 214, 61),
        ((11.08096, 47.881396), 13.5, 12.1, 96, 70),
        ((11.079526, 47.880628), 13, 7.4, 120, 68),
        ((11.079488, 47.880259), 13.5, 7.4, 200, 59),
        ((11.079508, 47.879958), 11.5, 6.4, 181, 55),
        ((11.079533, 47.879656), 12, 6.2, 122, 66),
        ((11.081381, 47.882033), 7.5, 4.9, 181, 60),
        ((11.081657, 47.882036), 7.5, 5, 161, 67),
        ((11.083658, 47.881195), 15, 10.3, 82, 69),
        ((11.08534, 47.88119), 12, 10.4, 92, 74),
        ((11.085346, 47.880055), 14, 10.7, 92, 74),
        ((11.081838, 47.880938), 10.4, 9, 92, 80),
        ((11.081998, 47.880522), 6.8, 4, 120, 62),
        ((11.082299, 47.880528), 6.8, 4, 233, 66),
        ((11.082675, 47.880525), 6.8, 4, 120, 62),
    ),
)

_RAISTING_DISHES = _dishes(
    "Raisting",
    2024,
    2020,
    (
        ((11.111264, 47.898837), 32, 22.9, 213, 56),
        ((11.114138, 47.899551), 28.8, 21.8, 197, 55),
        ((11.112791, 47.896939), 28.3, 21.7, 125, 70),
        ((11.113905, 47.899842), 19, 11.5, 216, 62),
        ((11.114555, 47.899332), 14, 7.3, 161, 60),
        ((11.114293, 47.899867), 11, 6.5, 126, 74),
        ((11.113731, 47.899379), 9, 5, 228, 63),
        ((11.113556, 47.897016), 11.8, 6.9, 123, 70),
        ((11.115756, 47.898827), 11.3, 6.4, 234, 64),
        ((11.116351, 47.8988), 11.3, 6.2, 230, 62),
        ((11.117368, 47.898777), 11.3, 5.9, 191, 53),
        ((11.117933, 47.898777), 11.3, 5.9, 196, 60),
    ),
)

WEILHEIM_RAISTING = Structures(
    lidar="laser_by",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17388, 3828, 17400, 3837),
    flights=(Flight(2024, day="2024-08-31"),),
    bare=(
        # The dishes.
        "65d9ef8c-0edf-4e1d-a758-96a827a8a44b",
        "122c1809-0da5-4567-b254-54b3c9252d93",
        "690ba5c4-34fb-4c20-bb57-61e13530fe22",
        "729ff671-f96c-435b-ba7b-a7b231f10d7f",
        "1472cbf6-4617-425d-a455-af5c44d89d35",
        "52711550-a3bb-488d-a6fe-1c0541e4b404",
        "e7d55f66-f296-4d31-b9a6-64c912f8ed7c",
        "5b322520-ac35-4965-a20d-9b1435689f11",
        "0ca150a4-d04d-4c77-8e50-9955724a6195",
        "fb0a8f9e-7d7b-4ad5-a9b3-cdaeaa130066",
        "c45033b4-4f6f-43bc-ade1-c6501fe850da",
        "4e673107-f99f-4b55-b5bc-b3255631f03f",
        # A slab.
        "ec435c24-bbbb-4753-a891-f9b58033bee7",
    ),
    cones=(*_WEILHEIM_DISHES.cones, *_RAISTING_DISHES.cones),
    # The lidar goes through it.
    radomes=(
        Radome(
            "86bc2233-546b-4e11-b0fc-a68d65519d6a",
            (11.115757, 47.902252),
            across=48,
            top=35,
            roof=4,
        ),
    ),
    models=(*_WEILHEIM_DISHES.models, *_RAISTING_DISHES.models),
    stood=(
        *_WEILHEIM_DISHES.stood,
        *_RAISTING_DISHES.stood,
        # Small dishes that stay flat.
        Stood(2020, 11.080350, 47.880948, 14, 16),
        Stood(2020, 11.081033, 47.880463, 6, 5),
        Stood(2020, 11.113875, 47.899392, 6, 6),
        Stood(2020, 11.114264, 47.899338, 5, 5),
        Stood(2020, 11.113661, 47.899590, 6, 6),
        Stood(2020, 11.114773, 47.899276, 5, 5),
        Stood(2020, 11.116983, 47.898754, 6, 6),
    ),
    unmapped_domes=(*_WEILHEIM_DISHES.feet, *_RAISTING_DISHES.feet),
    fitted=True,
    domes=True,
    domes_km=0.25,
)

GEO600 = Structures(
    lidar="dom1_ni",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17271, 3432, 17282, 3440),
    flights=(Flight(2025, day="2025-03-07"),),
    # A hedge beside it draws it west.
    moved=(("f06abd30-48d9-4b94-a4ac-60e9a90ae7d6", 1, -0.5),),
    fitted=True,
    domes=True,
)

BERGEDORF = Structures(
    lidar="dom1_hh",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17311, 3320, 17321, 3327),
    flights=(Flight(2024, day="2024-05-01"),),
    unmapped_domes=(("Hamburg Observatory, small dome", 10.241475, 53.480361, 4.3),),
    # Too small for the points of the lidar to say its shape.
    radomes=(
        Radome(
            "Hamburg Observatory, small dome",
            (10.241475, 53.480361),
            across=4.3,
            top=4.2,
            roof=2,
        ),
    ),
    # Sheds whose outlines have crowns.
    wooded=(
        Box.over(14, 10.2398, 53.4805, 10.24087, 53.4813),
        Box.over(14, 10.238, 53.4799, 10.2388, 53.4803),
    ),
    by_eye=(
        # The workshop, under trees.
        ("22ff4ac1-ff56-4217-acc4-43d8481926ac", 5.6),
        # The meridian circle, whose barrel roof would be a ball.
        ("f5754c55-5aa8-4c6b-9758-cf9cecbd5fae", 8),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

# As the lidar of the same day has them.
_WESTERBORK_DISHES = _dishes(
    "Westerbork",
    2025,
    0,
    (
        ((6.59177, 52.915257), 25, 14.2, 181, 7),
        ((6.593926, 52.915277), 25, 15.3, 147, 59),
        ((6.59605, 52.915256), 25, 14.2, 180, 1),
        ((6.598191, 52.915257), 25, 14.3, 180, 7),
        ((6.600331, 52.915257), 25, 14.2, 179, 7),
        ((6.602473, 52.915257), 25, 14.1, 181, 7),
        ((6.604612, 52.915255), 25, 14.1, 180, 0),
        ((6.606756, 52.915258), 25, 14.1, 165, 7),
        ((6.608897, 52.915257), 25, 14.2, 185, 7),
        ((6.611023, 52.915263), 25, 14.2, 178, 14),
        ((6.611526, 52.91527), 25, 13.4, 285, 39),
        ((6.612372, 52.915258), 25, 14.5, 179, 7),
        ((6.630835, 52.915274), 25, 16.4, 179, 71),
        ((6.631904, 52.915253), 25, 14.6, 180, 1),
    ),
)

WESTERBORK = Structures(
    lidar="AHN6-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16978, 3372, 16992, 3379),
    flights=(
        Flight(
            2025,
            day="2025-03-09",
            # At the dishes: of their rims, from the lidar to the photo.
            leans=(
                ("Westerbork, foot 1", 0.106, 0.127),
                ("Westerbork, foot 2", 0.05, 0.14),
                ("Westerbork, foot 3", -0.015, 0.14),
                ("Westerbork, foot 4", 0.11, 0.14),
                ("Westerbork, foot 5", 0.08, 0.15),
                ("Westerbork, foot 6", 0.01, 0.16),
                ("Westerbork, foot 7", -0.04, 0.155),
                ("Westerbork, foot 8", 0.1, 0.14),
                ("Westerbork, foot 9", 0.05, 0.15),
                ("Westerbork, foot 10", 0, 0.15),
                ("Westerbork, foot 11", 0.04, 0.155),
                ("Westerbork, foot 12", 0.08, 0.165),
                ("Westerbork, foot 13", 0.01, 0.2),
                ("Westerbork, foot 14", 0.01, 0.2),
                ("665c4a80-3d5c-4bfe-ae41-ea6d149d2b31", 0.02, 0.14),
                ("bced0657-696b-4921-babb-ef2932016c2b", 0, 0.16),
                ("f1ca19c0-7fec-4141-b562-e5ae89982c8c", -0.02, 0.155),
            ),
            # The sun at 13:15 UTC there.
            shadows=((6.6034, 52.915, 0.779, 1.572),),
        ),
    ),
    bare=(
        # Along the road, where the photo has grass.
        "b887fe05-2864-4cb6-b29e-b9b34a8739fc",
        "0aceac5d-596b-422b-acc1-dade88771941",
        "35a2e020-550d-47ed-8fa8-7e5e1158e6c9",
        "7113855c-358b-4419-98d4-171c82a6a343",
        "9f06d6e4-5b73-4a8b-83fb-81339d1cdf29",
        "23012983-3699-448c-9423-a2c2e5e53d54",
        # Slabs.
        "47ba209f-e6b9-47b9-8dbd-76b3a2dc6054",
        "ff5fe1b6-a588-46ba-93f3-fcdf1072230d",
        "65c95760-552f-4f90-9b01-30dd665a0391",
    ),
    cones=(
        *_WESTERBORK_DISHES.cones,
        # A hut under the fourth dish, whose height it takes from the lidar: kept low.
        Cone(
            "9acf5ba5-fa42-4e34-974d-d1a75fedb14b",
            (6.59813, 52.915276),
            4,
            3.6,
            3.6,
            0.3,
            0.5,
        ),
    ),
    models=_WESTERBORK_DISHES.models,
    stood=_WESTERBORK_DISHES.stood,
    unmapped_domes=_WESTERBORK_DISHES.feet,
    # Huts under crowns.
    wooded=(
        Box.over(14, 6.5925, 52.9164, 6.5928, 52.9168),
        Box.over(14, 6.5938, 52.9176, 6.594, 52.9178),
        Box.over(14, 6.5949, 52.9138, 6.5952, 52.914),
        Box.over(14, 6.6045, 52.9146, 6.6047, 52.9148),
    ),
    fitted=True,
    domes=True,
    domes_km=0.25,
)

# As in the lidar of the same day.
_DWINGELOO_DISH = _dishes(
    "Dwingeloo", 2025, 0, (((6.39635, 52.812145), 25, 13.3, 210, 60),)
)

DWINGELOO = Structures(
    lidar="AHN6-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16961, 3381, 16971, 3388),
    flights=(
        Flight(
            2025,
            day="2025-04-02",
            # Of the rim of the dish, from the lidar to the photo.
            leans=(("43e033a9-7e9c-47b9-9e63-e43264b035ae", -0.097, -0.065),),
            # The sun at 9:10 UTC there.
            shadows=((6.3963, 52.8121, -1.088, 1.052),),
        ),
    ),
    # The dish.
    bare=("c08a8c78-73ba-42dc-9bd2-067ce8d200d8",),
    cones=_DWINGELOO_DISH.cones,
    models=_DWINGELOO_DISH.models,
    stood=_DWINGELOO_DISH.stood,
    unmapped_domes=_DWINGELOO_DISH.feet,
    fitted=True,
    domes=True,
    domes_km=0.25,
)

LOFAR = Structures(
    lidar="AHN6-2025",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17004, 3372, 17014, 3379),
    # The fields of antennas, with the height of the map. It was edited after the
    # photo, which has them, but too low for a shadow.
    heights=tuple(
        (field, 0.7)
        for field in (
            "0c6d024d-ac06-4e84-b4dd-403a93b87f51",
            "0d9b407c-d563-4eb5-822b-5e0854dc239f",
            "0f82b3c9-5137-43c2-87ca-08e0576d189e",
            "150360df-4271-48c1-a2a3-6888a0acde28",
            "1739c286-b4e1-4ae4-8dd2-3e318962c8d4",
            "181b9b52-ae70-456b-98b8-459b6ac3bb30",
            "1f8362af-9d54-4528-878e-c39836e9c3bc",
            "2a604bc3-c749-4dd6-a31c-4a2a8a76752e",
            "2b23c206-8163-4f10-8200-1ea30475f2d2",
            "3d621c0f-7387-4cb9-a5d6-b773fd9f6b8d",
            "445665bd-677f-4e94-9410-924262b40c69",
            "45b1a534-1e5c-459d-8869-ce72d94ba76d",
            "4ff3aa1d-4227-4a66-a3d2-64481e834d5c",
            "50a58e3e-cade-4ddf-886e-f4ae74e99529",
            "55d2f3f0-efbe-4fb4-9f1e-19af63aa85ff",
            "5b884f68-87ee-4968-9862-89ecc721179e",
            "5c99a4da-de52-41c8-a79f-6147d983cf5a",
            "61f4c877-3711-4975-aef9-4fc5b7f25e44",
            "62054693-a8e9-4b79-bcd7-83aa4edaf03a",
            "655be315-86a1-49e6-bd5d-d7a1b820004a",
            "7862212c-7b65-4e22-907a-bf51286cfd7e",
            "804a7921-b2da-41bf-a256-0eea0b1c350e",
            "833febef-8de8-415b-a515-d7ca5b4f5dde",
            "94efe371-b7f5-46e5-8459-0f24622fcbe4",
            "9732eefc-faab-4bbc-8dd9-135c363b4b2f",
            "9d7b9010-2f52-4380-b269-cf2f698f3af7",
            "9e78a300-8a21-4993-88fa-9ef43d255fef",
            "ae611d04-4fec-482b-ae79-bb42e6c68def",
            "b1191540-717b-4f10-957e-c8203295db97",
            "b2e3b917-508d-4306-b323-5ad6c3e36413",
            "b6b96167-a9b5-4d71-aeea-ae5469d4eccb",
            "b9f1251a-f4ee-4f5b-aedf-2d514dbb4354",
            "c7748bc4-892c-474d-8f7d-f149fc085417",
            "d52f61df-2fb8-4de6-ada1-ed208bb2880a",
            "d54bbafa-14ea-4d2e-a483-4c3f55ccf6ab",
            "d7c8c71e-a654-45fa-a729-269399ab7196",
            "d931ccba-d7e8-467d-969b-f156158a83c9",
            "da85cd68-b75b-4b88-bc48-7094dcfa70f6",
            "dcc13910-72f3-47ab-9459-a140bdfdd1b1",
            "e1d35c62-cb71-4924-9ec0-8756a589996f",
            "e24480a7-6e8d-4da0-a958-fcfd46f3d406",
            "e83784bd-71ef-4d10-a02d-ec0ccef6548d",
            "ead19cde-4a57-4fca-b114-4cb9285ecf38",
            "ec567895-b7cc-46ad-8ade-3b6a3853a2d6",
            "ecfb17a5-9bf3-4a2d-965b-c5fb711d5cbf",
            "eddf2c08-a5d7-495b-8ca9-7198d2f5fed2",
            "ef6c9faf-9e2a-42d2-a695-34b47e0ebb56",
            "fdb16857-1c75-4672-bfe3-87c138248755",
        )
    ),
    flights=(
        Flight(
            2025,
            day="2025-03-09",
            # A field of antennas: nothing there is tall enough to show a lean.
            leans=(("0d9b407c-d563-4eb5-822b-5e0854dc239f", 0, 0),),
            # The sun at 13:00 UTC there.
            shadows=((6.8698, 52.915, 0.646, 1.565),),
        ),
    ),
    fitted=True,
    domes=True,
    domes_km=0.25,
)

ESTEC = Structures(
    lidar="AHN5",
    # The photo without the sea: the AHN has no files there, and its host does not
    # list those it has.
    area=(
        Box.of_tiles(14, 16787, 3436, 16788, 3436),
        Box.of_tiles(14, 16786, 3437, 16790, 3437),
        Box.of_tiles(14, 16784, 3438, 16790, 3439),
        Box.of_tiles(14, 16784, 3440, 16789, 3440),
        Box.of_tiles(14, 16784, 3441, 16788, 3441),
    ),
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16781, 3435, 16791, 3442),
    flights=(Flight(2025, day="2025-03-21"),),
    fitted=True,
    domes=True,
)

# As the photo and their shadows have them.
_REDU_DISHES = _dishes(
    "Redu",
    2026,
    0,
    (
        ((5.148023, 50.002469), 20.2, 10.6, 0, 43),
        ((5.145355, 50.00046), 15, 11, 90, 22),
        ((5.144953, 50.00328), 13.5, 9.6, 165, 52),
        ((5.146918, 50.001909), 9.3, 6.8, 205, 52),
        ((5.147991, 50.001907), 9.4, 7.3, 165, 52),
        ((5.145087, 50.005341), 9.3, 5.8, 160, 52),
    ),
)

REDU = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16847, 3637, 16857, 3644),
    flights=(
        Flight(
            2026,
            day="2026-04-06",
            # The sun at 14:00 UTC there.
            shadows=((5.1467, 50.0019, 0.918, 0.901),),
        ),
    ),
    # The dishes.
    bare=(
        "72432d4f-d849-46c2-b321-8698bd0af64c",
        "6143ee4b-d1b2-48f4-b775-b58abdfc865e",
        "a43a8892-6723-44f0-ae1d-bdd85bc73a5f",
        "9d14cad9-d258-42a3-b09d-bbac8aa0c927",
        "97419d2a-de8b-44a1-b180-504c7e5fae5b",
        "3382d8a6-5612-4d51-a424-caf7580cef3a",
    ),
    cones=_REDU_DISHES.cones,
    models=_REDU_DISHES.models,
    stood=_REDU_DISHES.stood,
    unmapped_domes=_REDU_DISHES.feet,
)

UCCLE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16775, 3564, 16785, 3571),
    flights=(
        Flight(
            2024,
            day="2024-08-13",
            leans=tuple(
                (building, 0, 0.42)
                for building in (
                    "a44e1f00-c335-4d0d-b2d2-42ba088873c7",
                    "8e1b88f8-e6f1-405b-9805-2bfd395794ff",
                    "ea4ea3c5-b9a6-400b-89a1-36c5ba7148e8",
                    "68f8e51f-b56b-4ff8-b62e-e7451ce8d9d9",
                    "be81af2e-1ea5-4957-942b-39e2b0a1c284",
                    "aa8bd9af-4619-414c-bf4b-3bf52b450f5d",
                    "a25d6b64-53c8-4990-afab-42b78112f9bc",
                )
            ),
            # The sun at 13:00 UTC there.
            shadows=((4.3586, 50.7982, 0.39, 0.718),),
        ),
    ),
    # Their heights are from how far they lean in the photo.
    radomes=(
        Radome(
            "8e1b88f8-e6f1-405b-9805-2bfd395794ff",
            (4.358968, 50.798085),
            across=11,
            top=12.5,
            roof=6,
            wall=1,
        ),
        Radome(
            "ea4ea3c5-b9a6-400b-89a1-36c5ba7148e8",
            (4.358531, 50.798075),
            across=8,
            top=13,
            roof=7,
            wall=2,
        ),
        # The Carte du Ciel.
        Radome(
            "68f8e51f-b56b-4ff8-b62e-e7451ce8d9d9",
            (4.35875, 50.797607),
            across=8.7,
            top=10.3,
            roof=5,
            wall=1,
        ),
        # The Schmidt telescope.
        Radome(
            "be81af2e-1ea5-4957-942b-39e2b0a1c284",
            (4.357894, 50.797526),
            across=10,
            top=11,
            roof=5.5,
            wall=0.5,
        ),
        # The double astrograph.
        Radome(
            "aa8bd9af-4619-414c-bf4b-3bf52b450f5d",
            (4.357631, 50.797976),
            across=8.3,
            top=9.7,
            roof=5,
            wall=0.5,
        ),
        # The Sun's telescope.
        Radome(
            "a25d6b64-53c8-4990-afab-42b78112f9bc",
            (4.359493, 50.79859),
            across=6.3,
            top=9.2,
            roof=6,
        ),
    ),
    # From how far their roofs lean.
    by_eye=(
        ("a44e1f00-c335-4d0d-b2d2-42ba088873c7", 12),
        ("24d7f98a-63dd-4ea2-9f20-b74b1635a837", 8),
    ),
)

GARCHING = Structures(
    lidar="laser_by",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17441, 3795, 17451, 3802),
    flights=(Flight(2024, day="2024-08-30"),),
    # A lawn in the photo.
    bare=("d9e6c18e-45e0-4abd-a29c-d68f4bad9be3",),
    fitted=True,
    domes=True,
    domes_km=0.25,
)

ESOC = Structures(
    lidar="dom1_he",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17164, 3649, 17173, 3656),
    flights=(Flight(2025, day="2025-06-20"),),
    fitted=True,
    domes=True,
    domes_km=0.25,
    unmapped_domes=(
        ("Darmstadt, east dome", 8.613515, 49.870404, 10.2),
        ("Darmstadt, west dome", 8.612202, 49.870223, 11),
    ),
)

TELEGRAFENBERG = Structures(
    lidar="als_bb",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17568, 3420, 17578, 3427),
    flights=(Flight(2024, day="2024-04-30"),),
    bare=(
        # Gardens and a yard in the photo.
        "6d21ecb9-3990-40b3-8b71-67329e9ba87b",
        "4e669cfe-4cc5-4b47-83eb-358a9f721606",
        "4954290a-6186-4877-b5f7-f88a743336e8",
        "22a2430d-44ca-4ed5-9d41-ce8a4e41159b",
    ),
    unmapped_domes=(
        ("Telegrafenberg, west dome", 13.063859, 52.380506, 8),
        ("Telegrafenberg, east dome", 13.064596, 52.380505, 8),
    ),
    # Sheds whose outlines have crowns.
    wooded=(
        Box.over(14, 13.062302, 52.380587, 13.063427, 52.380935),
        Box.over(14, 13.062826, 52.378733, 13.063192, 52.379436),
        Box.over(14, 13.064134, 52.378413, 13.064448, 52.379212),
        Box.over(14, 13.064892, 52.379756, 13.065049, 52.379868),
        Box.over(14, 13.066279, 52.379436, 13.066593, 52.379979),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

FIGL = Structures(
    lidar="bev_als",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17828, 3811, 17837, 3818),
    flights=(
        Flight(
            2023,
            # One of those between 29 June and 23 July.
            day="2023-07-05",
            leans=(
                ("a3e99aa1-8c15-457c-8e48-32049c12006d", -0.04, 0.28),
                ("0397b046-588e-4ece-8e18-fcba98b396a6", -0.04, 0.28),
            ),
            # The sun at 09:15 UTC there: too few buildings say it.
            shadows=((15.9207, 48.0825, -0.489, 0.423),),
        ),
    ),
    # The gallery around it draws the great dome's building west.
    moved=(
        ("a3e99aa1-8c15-457c-8e48-32049c12006d", 0.1, 1.4),
        ("0397b046-588e-4ece-8e18-fcba98b396a6", 0, 0.5),
    ),
    unmapped_domes=(
        ("Leopold Figl Observatory, great dome", 15.920745, 48.082547, 11.8),
        ("Leopold Figl Observatory, small dome", 15.921337, 48.082514, 4),
    ),
    # Too small for the points of the lidar to say its shape.
    radomes=(
        Radome(
            "Leopold Figl Observatory, small dome",
            (15.921337, 48.082514),
            across=4,
            top=9.8,
            roof=7.8,
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

VIENNA_OBSERVATORY = Structures(
    lidar="bev_als",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17866, 3798, 17875, 3805),
    flights=(
        Flight(
            2024,
            # One of those between 21 and 31 July.
            day="2024-07-26",
            leans=(("82034048-163d-4a1c-b02c-9a7203483990", 0, -0.21),),
            # The sun at 10:00 UTC there.
            shadows=((16.3342, 48.2318, -0.292, 0.539),),
        ),
    ),
    unmapped_domes=(
        ("Vienna Observatory, great dome", 16.334175, 48.231923, 14.5),
        ("Vienna Observatory, north dome", 16.334177, 48.232205, 9),
        ("Vienna Observatory, west dome", 16.333756, 48.231924, 9),
        ("Vienna Observatory, east dome", 16.334594, 48.231923, 9),
    ),
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.15,
)

# The two that stand open, both pointing up.
_AWARUA_DISHES = _dishes(
    "Awarua",
    2022,
    2021,
    (
        ((168.381203, -46.528683), 3.9, 2.8, 0, 0),
        ((168.381785, -46.529532), 3.8, 2.4, 0, 0),
        ((168.381233, -46.529678), 3.2, 2.8, 0, 0),
    ),
)
_AWARUA_NEW_DOMES = (
    ("e1b86074-ac25-49cb-93f7-8df26eac323c", 168.381089, -46.53006, 8.1, 7.3),
    ("e0e44584-6358-43a3-ad08-2dc63a5ecdce", 168.38178, -46.530058, 8.1, 7.3),
    ("b412a7b5-047d-4e7f-a58f-128207e86ca7", 168.382732, -46.530107, 6.1, 5.5),
    ("f438da29-367a-4f8a-8622-b9e2195e30f9", 168.38223, -46.530426, 8.1, 7.4),
)

AWARUA = Structures(
    lidar="NZ21_South",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 31705, 12423, 31714, 12430),
    flights=(
        Flight(
            2022,
            day="2022-02-21",
            # Of the domes, from the lidar to the photo.
            leans=(
                ("0f0b031d-9244-4a42-b5c6-1092f39403e5", -0.03, 0.05),
                ("3e87c0b9-0cf9-49a4-8b38-613f70dbe5ad", -0.03, 0.05),
            ),
            # The sun at 23:30 UTC of the day before there.
            shadows=((168.3811, -46.5289, -0.496, -0.701),),
        ),
    ),
    bare=(
        # The dishes.
        "6a659670-fd8a-4e5a-8022-226f9d29cee0",
        "6da72694-9e66-4b8d-9376-71f56450f4c6",
        "ebef9cc3-f03e-446f-9aee-442e13a0cbfd",
        # An open antenna.
        "67613b49-6e13-445e-906f-13af6712eeb8",
        # A slab.
        "3400a844-99d8-45e9-a315-159db1df7a4e",
    ),
    # Newer than the lidar: as high as their shadows are long, like those beside them.
    radomes=tuple(
        Radome(dome, (lon, lat), across, top, roof=0.5, wall=0.5)
        for dome, lon, lat, across, top in _AWARUA_NEW_DOMES
    ),
    # The lidar has nothing of them to move them to.
    moved=tuple((dome, 0, 0) for dome, *_ in _AWARUA_NEW_DOMES),
    cones=_AWARUA_DISHES.cones,
    models=_AWARUA_DISHES.models,
    stood=_AWARUA_DISHES.stood,
    unmapped_domes=_AWARUA_DISHES.feet,
    fitted=True,
    domes=True,
)

# As the lidar has them: they stand alike in the photo.
_WARKWORTH_DISHES = _dishes(
    "Warkworth",
    2024,
    0,
    (
        ((174.66295, -36.433132), 31, 18.1, 0, 6),
        ((174.663267, -36.434813), 12.3, 6.5, 90, 10),
    ),
)

WARKWORTH = Structures(
    lidar="NZ24_Auckland2",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 32278, 11504, 32286, 11511),
    flights=(
        Flight(
            2024,
            # Between 1 February 2024 and 6 March 2025: the sun stood as high as it
            # does then, or late in November.
            day="2025-01-15",
            # Of their rims, from the lidar to the photo.
            leans=(
                ("Warkworth, foot 1", 0.18, -0.07),
                ("Warkworth, foot 2", 0.15, 0.1),
            ),
            # The sun at 21:25 UTC of the day before there.
            shadows=((174.663, -36.434, -0.92, -0.125),),
        ),
    ),
    # The dish of 30 m.
    bare=("b9066277-a610-42d7-a8e3-15b70f6ec6c7",),
    cones=_WARKWORTH_DISHES.cones,
    models=_WARKWORTH_DISHES.models,
    stood=_WARKWORTH_DISHES.stood,
    unmapped_domes=_WARKWORTH_DISHES.feet,
    fitted=True,
    hilly=True,
    domes=True,
    domes_km=0.25,
)

MOUNT_JOHN = Structures(
    lidar="NZ16_Canterbury",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 31895, 12192, 31904, 12199),
    flights=(
        Flight(
            2021,
            # Between 14 January and 19 March: the sun stood as high as it does then.
            day="2021-01-28",
            # The sun at 01:40 UTC there.
            shadows=((170.4645, -43.986, 0.23, -0.47),),
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

_MITAKA_DISH = _dishes("Mitaka", 2019, 0, (((139.535675, 35.67471), 6, 5.5, 195, 50),))

MITAKA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29080, 4941, 29089, 4948),
    flights=(
        Flight(
            2019,
            # Nobody says the day: the shadows of two tall buildings do, to a week.
            day="2019-10-13",
            leans=(
                ("2b806827-d378-44b8-ac4c-2fa265f7b362", -0.12, 0.02),
                ("c33ebeea-d8ff-4bcf-ae48-3a0c25cc7b40", -0.12, 0.02),
            ),
            # The sun at 04:35 UTC there.
            shadows=((139.537, 35.6746, 0.857, 0.988),),
        ),
    ),
    radomes=(
        # The refractor of 65 cm, as high as the map has it.
        Radome(
            "da6c0ea0-e7ed-4b83-8984-118214e498b9",
            (139.536759, 35.674272),
            across=14.6,
            top=18.4,
            roof=9,
            wall=2,
        ),
        # As high over the roof as its shadow is long.
        Radome(
            "c33ebeea-d8ff-4bcf-ae48-3a0c25cc7b40",
            (139.536589, 35.675941),
            across=9,
            top=20.9,
            roof=14.2,
            wall=2,
        ),
    ),
    cones=_MITAKA_DISH.cones,
    models=_MITAKA_DISH.models,
    stood=_MITAKA_DISH.stood,
    unmapped_domes=_MITAKA_DISH.feet,
    gsi=True,
)

_SAGAMIHARA_OFFICES = (
    ("010562d9-abf4-4295-91d7-5e15e6855c0e", 29),
    ("1dec852b-1bd7-4398-8f14-f81e312c709c", 30),
    ("a0935be7-79d9-4b7f-b02b-a71baee08748", 19),
    ("507674df-8a47-4b81-ac60-48233be54d1c", 14),
    ("fd8c7421-df29-4b16-81eb-66051c953369", 11),
    ("43fedeb3-30bc-49e6-a29b-20faf490e1e8", 11),
    ("f6745829-620d-44fb-b530-e5f8bf9b5641", 10),
    ("e7e9bc59-79c7-46af-87b8-37f20e5d4c08", 10),
    ("81e00c46-8cda-429e-b8ab-6d29a60ce0b5", 10),
    ("1baaf0a2-8dbf-4cd3-8365-0b5818375601", 8),
)

SAGAMIHARA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29068, 4951, 29076, 4958),
    flights=(
        Flight(
            2019,
            # Nobody says the day: the shadows are as short as at the start of August.
            day="2019-08-05",
            # From its storeys, and how far its roof lies from its foot.
            leans=(("010562d9-abf4-4295-91d7-5e15e6855c0e", -0.19, 0.19),),
            # The sun at 02:15 UTC there.
            shadows=((139.3952, 35.5584, -0.148, 0.331),),
        ),
    ),
    radomes=(
        # A ball on legs.
        Radome(
            "Sagamihara, ball",
            (139.393311, 35.557265),
            across=15,
            top=16,
            roof=1,
        ),
        # The telescope on the roof.
        Radome(
            "010562d9-abf4-4295-91d7-5e15e6855c0e",
            (139.395266, 35.558089),
            across=6.5,
            top=33,
            roof=29,
        ),
    ),
    unmapped_domes=(("Sagamihara, ball", 139.393311, 35.557265, 9),),
    gsi=True,
    # The first from its storeys, the others from how far they lean beside it.
    by_eye=_SAGAMIHARA_OFFICES,
)

HIGASHI_HIROSHIMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28465, 5059, 28473, 5066),
    flights=(
        Flight(
            2023,
            # Nobody says the day: the sun was as far north as in June.
            day="2023-06-10",
            # The dome stands straight on its outline.
            leans=(("f947a689-1108-4929-8a2c-7df89c9a37bd", 0, 0),),
            # The sun at 00:30 UTC there.
            shadows=((132.77696, 34.37769, -0.727, 0.098),),
        ),
    ),
    # The yard.
    bare=(
        "6c9067a9-880d-425f-afda-7d55c3056a0c",
        "b397602c-a632-400b-b82e-f2c2c6e2698d",
    ),
    radomes=(
        # As wide, and with the axis of the telescope as high, as in the observatory's
        # report of 2011. The roof is from its shadow.
        Radome(
            "f947a689-1108-4929-8a2c-7df89c9a37bd",
            (132.776952, 34.377694),
            across=10,
            top=13.2,
            roof=5.6,
            wall=2.6,
        ),
    ),
    gsi=True,
)

NISHI_HARIMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28607, 5000, 28615, 5007),
    flights=(
        Flight(
            2020,
            # Nobody says the day: red leaves among green ones, and the shadows.
            day="2020-11-12",
            leans=(
                ("9f000841-798c-4df1-b27e-704d49bfd768", 0, 0),
                ("fe39b43f-09ff-4831-a322-fede8ec4b76a", 0, 0),
            ),
            # The sun at 00:45 UTC there.
            shadows=((134.3356, 35.0254, -0.971, 1.45),),
        ),
    ),
    # Its outline is 5 m off and has half of the dome.
    traced=(
        (
            "9f000841-798c-4df1-b27e-704d49bfd768",
            (
                (134.335382, 35.025412),
                (134.335453, 35.025412),
                (134.335453, 35.02548),
                (134.335673, 35.02548),
                (134.335673, 35.025412),
                (134.335741, 35.025412),
                (134.335741, 35.02529),
                (134.335631, 35.02529),
                (134.335637, 35.02522),
                (134.335615, 35.025175),
                (134.33556, 35.025157),
                (134.335505, 35.025175),
                (134.335483, 35.02522),
                (134.335489, 35.02529),
                (134.335382, 35.02529),
            ),
        ),
    ),
    moved=(("fe39b43f-09ff-4831-a322-fede8ec4b76a", 0.9, -1.1),),
    # Their heights are from their shadows.
    radomes=(
        # The Nayuta telescope.
        Radome(
            "9f000841-798c-4df1-b27e-704d49bfd768",
            (134.33556, 35.02522),
            across=14.6,
            top=19.3,
            roof=11,
            wall=1,
        ),
        # The telescope of 60 cm.
        Radome(
            "fe39b43f-09ff-4831-a322-fede8ec4b76a",
            (134.335865, 35.025721),
            across=7,
            top=15.5,
            roof=7,
            wall=5,
        ),
    ),
    gsi=True,
    # Their shadows run into others, which makes them too long: the usual height.
    by_eye=(
        ("dc004953-89a9-4a04-94b4-8d2b5d142d79", 8),
        ("102a476b-5ac4-40e8-bce1-64d350fbfe4c", 10),
    ),
)

CALAR_ALTO = Structures(
    lidar="rediam_2020",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16147, 4800, 16156, 4807),
    flights=(
        Flight(
            2025,
            # The catalogue says June.
            day="2025-06-15",
            # Another strip has the 3.5 m.
            leans=(
                ("fac337bf-cff8-4d2e-9dae-fae0c10f4f00", 0.15, 0.37),
                ("44a70a7a-f99e-4ad6-b688-a87b4446d8a9", 0.15, 0.37),
                ("8488410d-5fc3-47bb-8544-596ce9fa6476", -0.1, -0.4),
                ("ad3a302a-c4e7-4e2d-ad86-3f11d77c627f", -0.1, -0.4),
                ("44bd962e-c9aa-4f1d-8fce-74cd7beefac6", -0.1, -0.4),
                ("2f08d944-abb5-4072-b492-23f8b1a3f6f6", -0.1, -0.4),
            ),
            shadows=(
                (-2.5468, 37.2209, -0.3, 0.23),  # the sun at 11:00 UTC
                (-2.5468, 37.2229, -1.275, -0.046),  # at 08:15 UTC
            ),
        ),
    ),
    # The lidar has a slope for the domes. Their tops are those of the IGN's
    # surface of 5 m, but for the 1.5 m.
    radomes=(
        # The 3.5 m.
        Radome(
            "fac337bf-cff8-4d2e-9dae-fae0c10f4f00",
            (-2.546783, 37.220882),
            across=33.4,
            top=43.3,
            roof=26.6,
        ),
        # The 2.2 m.
        Radome(
            "8488410d-5fc3-47bb-8544-596ce9fa6476",
            (-2.54607, 37.223167),
            across=21,
            top=29.1,
            roof=13,
            wall=6.1,
        ),
        # The 1.23 m.
        Radome(
            "ad3a302a-c4e7-4e2d-ad86-3f11d77c627f",
            (-2.547519, 37.223174),
            across=12.6,
            top=15.4,
            roof=9.1,
        ),
        # The Schmidt telescope.
        Radome(
            "44bd962e-c9aa-4f1d-8fce-74cd7beefac6",
            (-2.54818, 37.224004),
            across=12.9,
            top=14.5,
            roof=8,
        ),
        # The 1.5 m.
        Radome(
            "2f08d944-abb5-4072-b492-23f8b1a3f6f6",
            (-2.548333, 37.225016),
            across=11,
            top=15,
            roof=9,
            wall=0.5,
        ),
    ),
    moved=(
        ("fac337bf-cff8-4d2e-9dae-fae0c10f4f00", 0, 2),
        ("ad3a302a-c4e7-4e2d-ad86-3f11d77c627f", 2.5, -0.4),
        ("44bd962e-c9aa-4f1d-8fce-74cd7beefac6", 0, 0.5),
        ("2f08d944-abb5-4072-b492-23f8b1a3f6f6", 0.4, 1.2),
    ),
    traced=(
        (
            "8488410d-5fc3-47bb-8544-596ce9fa6476",
            (
                (-2.54621, 37.223061),
                (-2.545936, 37.223061),
                (-2.545936, 37.223266),
                (-2.54621, 37.223266),
            ),
        ),
    ),
    # Upright walls so high hide as much as the domes.
    by_eye=(
        ("fac337bf-cff8-4d2e-9dae-fae0c10f4f00", 30),
        ("8488410d-5fc3-47bb-8544-596ce9fa6476", 24),
        ("ad3a302a-c4e7-4e2d-ad86-3f11d77c627f", 12.5),
        ("44bd962e-c9aa-4f1d-8fce-74cd7beefac6", 11.5),
        ("2f08d944-abb5-4072-b492-23f8b1a3f6f6", 9),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

# The middle of its tower, and of its elevation axis for NASA's dish, whose own is
# nearer to its rim.
_IRAM_TOWER = -3.392605, 37.06614
_IRAM_30M = -3.392541, 37.066086

SIERRA_NEVADA = Structures(
    lidar="rediam_2020",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16071, 4814, 16079, 4821),
    flights=(
        Flight(
            2025,
            # The catalogue says June.
            day="2025-06-15",
            leans=(
                ("4c27c9b5-6579-4aeb-9b4e-98dd4257da7e", 0, 0),
                ("dda5b793-eccc-4554-86ed-af96d5dae0d7", 0, -0.43),
            ),
            # The sun at 13:30 UTC there.
            shadows=((-3.3893, 37.0645, 0.32, 0.223),),
        ),
    ),
    cones=(
        Cone(
            "IRAM, tower",
            _IRAM_TOWER,
            sides=16,
            foot=19,
            top=12,
            start=14,
            height=19,
        ),
    ),
    models=(
        Model(
            _DSN_34M,
            *_IRAM_30M,
            height=None,
            heading=136,
            scale=30 / 34,
            tip=88,
            alone=True,
            raised=5.9,
        ),
    ),
    stood=(
        *_tipped(2025, _IRAM_30M, 30, 21, 8.7, 136, 88),
        Stood(2020, *_IRAM_TOWER, 44, 40),
    ),
    # The domes of the 1.5 m and the 0.9 m, which the lidar lacks. The top of the
    # first is that of the IGN's surface of 5 m.
    radomes=(
        Radome(
            "dda5b793-eccc-4554-86ed-af96d5dae0d7",
            (-3.386037, 37.062877),
            across=8.4,
            top=9.8,
            roof=6,
        ),
        Radome(
            "Sierra Nevada, east half",
            (-3.385826, 37.06287),
            across=7.7,
            top=9.5,
            roof=6,
        ),
    ),
    traced=(
        (
            "dda5b793-eccc-4554-86ed-af96d5dae0d7",
            (
                (-3.386093, 37.062825),
                (-3.385932, 37.062825),
                (-3.385932, 37.062924),
                (-3.386093, 37.062924),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "Sierra Nevada, east half",
            (
                (-3.385932, 37.062825),
                (-3.385793, 37.062825),
                (-3.385793, 37.062924),
                (-3.385932, 37.062924),
            ),
        ),
    ),
    unmapped_domes=(("IRAM, tower", *_IRAM_TOWER, 19),),
    by_eye=(
        ("dda5b793-eccc-4554-86ed-af96d5dae0d7", 6),
        ("Sierra Nevada, east half", 6),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

LA_SAGRA = Structures(
    lidar="rediam_2020",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16146, 4731, 16154, 4738),
    flights=(
        Flight(
            2025,
            # The catalogue says July.
            day="2025-07-15",
            leans=(
                ("8d955431-c477-40c4-877a-8d193635e300", -0.1, 0.25),
                ("9fc1584f-9932-4d94-9f13-03bf4fc8fe32", -0.1, 0.25),
            ),
            # The sun at 08:45 UTC there.
            shadows=((-2.566, 37.9828, -1.109, 0.087),),
        ),
    ),
    # Too few cells of the lidar for a ball, but they say how high it is.
    radomes=(
        Radome(
            "9fc1584f-9932-4d94-9f13-03bf4fc8fe32",
            (-2.565803, 37.982865),
            across=5.8,
            top=3.7,
            roof=0.8,
        ),
        Radome(
            "4c5cde27-1cad-42de-82a0-b3dab5125a77",
            (-2.56604, 37.982828),
            across=3.8,
            top=2.6,
            roof=0.7,
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

MONTSEC = Structures(
    lidar="icgc_2021_2023",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 16446, 4360, 16454, 4367),
    flights=(
        Flight(
            2024,
            # The catalogue says July.
            day="2024-07-15",
            leans=(("73983569-63a7-452b-af0f-e30e2f2972b2", 0.1, 0.27),),
            # The sun at 09:30 UTC there.
            shadows=((0.7297, 42.0516, -0.733, 0.278),),
        ),
    ),
    unmapped_domes=(("Joan Oró Telescope", 0.729651, 42.051643, 7.7),),
    fitted=True,
    hilly=True,
    domes=True,
)

LISBON_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 15543, 4665, 15551, 4671),
    flights=(
        Flight(
            2025,
            # One of those between 26 April and 15 July, when the grass was dry.
            day="2025-06-05",
            leans=(("2efa48a9-3f5d-3ed1-8a57-c890febe9bf4", 0, 0),),
            # The sun at 10:30 UTC there.
            shadows=((-9.1874, 38.7105, -0.561, 0.226),),
        ),
    ),
    # The heights of the observatory are from its shadows.
    radomes=(
        Radome(
            "2efa48a9-3f5d-3ed1-8a57-c890febe9bf4",
            (-9.187434, 38.710518),
            across=12.2,
            top=21,
            roof=15,
        ),
    ),
    parts=("8d72d60a-4b90-42b1-a491-237fe1eb2561",),
    # Within the outline under the dome.
    bare=(
        "04d148cb-9bbc-3d5e-afb3-afafe175aff5",
        "e9d93630-efe5-3a34-86f4-1e14e3085b7b",
    ),
    by_eye=(
        ("2efa48a9-3f5d-3ed1-8a57-c890febe9bf4", 15),
        # The north, south, west and east wings.
        ("61a224c2-7beb-320d-a3fa-1df6d30e9185", 8.6),
        ("b9167a16-ab6d-3770-8fba-5808020867b5", 8.6),
        ("49266253-d64f-307a-8545-49708ffa8059", 8.6),
        ("85edab9e-5f95-3a0a-9fd8-7a8814e06fad", 8.6),
        # What joins them, and their ends.
        ("876b23fc-7850-3afc-b40b-17a7e5d18300", 5.8),
        ("ed4ff4f2-6b0c-3665-92bc-c159561cbe97", 5.8),
        ("6039f03e-25d1-343b-921e-9fbb65545cb4", 5.8),
        ("eca595f6-a013-38af-a5cc-4ddbb183f18e", 5.8),
    ),
)

_IRBENE_DISHES = _dishes(
    "Irbene",
    2016,
    2015,
    (
        ((21.854787, 57.553373), 32, 25.6, 0, 2),
        ((21.847349, 57.559361), 16, 21.8, 180, 3),
    ),
)

IRBENE = Structures(
    lidar="lgia_las",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 18367, 2949, 18378, 2956),
    flights=(
        Flight(
            2016,
            day="2016-05-05",
            # Of their rims, from the lidar to the photo.
            leans=(("Irbene, foot 1", 0.19, -0.27), ("Irbene, foot 2", 0.07, -0.16)),
            # The sun at 12:15 UTC there.
            shadows=((21.851, 57.556, 0.61, 0.818),),
        ),
    ),
    # The two dishes and the houses under them, drawn below.
    bare=(
        "31f24626-eca3-40f3-87e9-bd9ca570d3b9",
        "a367ae90-bc54-4a7d-850f-900a79eabe09",
    ),
    cones=(
        # The houses, whose roofs the lidar has around the dishes.
        Cone("Irbene, foot 1", (21.854787, 57.553373), 16, 33.4, 33.2, 4.6, 4.7),
        Cone("Irbene, foot 2", (21.847349, 57.559361), 8, 20.6, 9.3, 7.8, 10, turn=13),
        *_IRBENE_DISHES.cones,
    ),
    models=_IRBENE_DISHES.models,
    stood=(
        *_IRBENE_DISHES.stood,
        # The old dish of the smaller one, on the ground: no tree.
        Stood(2015, 21.846876, 57.559282, across=18, height=4.5),
    ),
    unmapped_domes=_IRBENE_DISHES.feet,
    fitted=True,
    domes=True,
)

_VIRGO_CENTRE = "36094419-73d3-4b81-bc75-24e3f5391d9f"
_VIRGO_NORTH_MIDDLE = "5585b7fc-6caa-436e-9b5d-ce0bb333620e"
_VIRGO_NORTH_END = "c0764c27-e8c9-45f2-a6bb-cc7312060a3d"
_VIRGO_WEST_MIDDLE = "d73e4a1d-790f-4537-ac3b-3f939e8c3c49"
_VIRGO_WEST_END = "3bc23dfe-627e-4dea-9702-97567320dd0a"
# Pieces of some 80 m.
_VIRGO_PARTS = tuple(part / 18 for part in range(19))

VIRGO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17334, 4216, 17343, 4222),
    flights=(
        Flight(
            2024,
            day="2024-12-05",
            leans=(
                (_VIRGO_CENTRE, -0.06, 0.17),
                (_VIRGO_NORTH_MIDDLE, -0.17, 0),
                (_VIRGO_NORTH_END, -0.15, 0.05),
                (_VIRGO_WEST_MIDDLE, 0.03, 0.28),
                (_VIRGO_WEST_END, 0, -0.17),
            ),
            # The sun from 10:15 to 10:45 UTC there.
            shadows=(
                (10.5194, 43.6652, -0.555, 2.317),
                (10.511, 43.6444, -0.393, 2.287),
                (10.517, 43.657, -0.393, 2.287),
                (10.4693, 43.6404, -0.393, 2.287),
                (10.5045, 43.6314, -0.238, 2.267),
                (10.4865, 43.636, -0.238, 2.267),
            ),
        ),
    ),
    # The arms, drawn below: an outline of 1.5 km has one foot.
    bare=(
        "f88b142f-8af1-4b02-ac1d-4ec63800f51e",
        "cec13f15-d823-465d-b79a-c0728de4f889",
        "87ef4e92-7dc5-4f1a-af18-bb82ed1c09fd",
        "09aac172-23bf-4303-b7ba-8e7a82ca1431",
    ),
    # Of the ends, only the tall block.
    traced=(
        (
            _VIRGO_NORTH_END,
            (
                (10.516789, 43.65686),
                (10.516874, 43.657062),
                (10.516913, 43.657103),
                (10.517077, 43.657079),
                (10.516958, 43.656823),
            ),
        ),
        (
            _VIRGO_WEST_END,
            (
                (10.469196, 43.640498),
                (10.469247, 43.640489),
                (10.469535, 43.640415),
                (10.469484, 43.640308),
                (10.469177, 43.640386),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "North end, wing",
            (
                (10.516913, 43.657103),
                (10.516933, 43.657124),
                (10.517051, 43.65722),
                (10.517167, 43.657272),
                (10.517077, 43.657079),
            ),
        ),
        (
            "West end, wing",
            (
                (10.46885, 43.640469),
                (10.468912, 43.640488),
                (10.468991, 43.6405),
                (10.469078, 43.640506),
                (10.469166, 43.640503),
                (10.469196, 43.640498),
                (10.469177, 43.640386),
            ),
        ),
        *_cut(
            "North arm",
            ((10.5045094, 43.6315185), (10.5045843, 43.6314994)),
            ((10.5107555, 43.6443561), (10.5108304, 43.644337)),
            _VIRGO_PARTS,
        ),
        *_cut(
            "North arm, outer",
            ((10.5109174, 43.644689), (10.5109924, 43.6446699)),
            ((10.5168357, 43.6568528), (10.5169106, 43.6568337)),
            _VIRGO_PARTS,
        ),
        *_cut(
            "West arm",
            ((10.5043731, 43.6314108), (10.5043995, 43.631465)),
            ((10.4866563, 43.6359375), (10.4866828, 43.6359917)),
            _VIRGO_PARTS,
        ),
        *_cut(
            "West arm, outer",
            ((10.4862007, 43.6360539), (10.4862271, 43.6361081)),
            ((10.4694887, 43.6403239), (10.4695151, 43.6403781)),
            _VIRGO_PARTS,
        ),
    ),
    # From their shadows.
    by_eye=(
        (_VIRGO_CENTRE, 15),
        (_VIRGO_NORTH_MIDDLE, 9.4),
        (_VIRGO_NORTH_END, 17),
        (_VIRGO_WEST_MIDDLE, 8.5),
        (_VIRGO_WEST_END, 17),
        # The arm of the mode cleaner, whose shadow runs into the west arm.
        ("3c1439b0-ebe3-4b4e-8124-da3cdfe6a730", 2.2),
        ("North end, wing", 7),
        ("West end, wing", 7),
        *(
            (f"{arm} {number}", 3.2)
            for arm in ("North arm", "North arm, outer", "West arm", "West arm, outer")
            for number in range(1, 19)
        ),
    ),
)

_NOBEYAMA_45M = (138.472516, 35.944509), 45, 22.8, 188, 64
# The array of 10 m dishes, parked together.
_NOBEYAMA_10M = (
    (138.470043, 35.941756),
    (138.470264, 35.941756),
    (138.470411, 35.941755),
    (138.47093, 35.941755),
    (138.470231, 35.941986),
    (138.470559, 35.942338),
)
_NOBEYAMA_DISHES = _dishes(
    "Nobeyama",
    2022,
    0,
    (
        _NOBEYAMA_45M,
        *((place, 10, 7.5, 150, 46) for place in _NOBEYAMA_10M[:-1]),
        (_NOBEYAMA_10M[-1], 10, 7.5, 150, 58),
    ),
)

NOBEYAMA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28983, 4916, 28992, 4923),
    flights=(
        Flight(
            2022,
            # Nobody says the day: golden larches, and the shadow of the large dish.
            day="2022-11-02",
            leans=(
                ("Control Room", 0.08, 0.05),
                ("e5b738b0-ca0d-4e59-9654-7fbe2c8b062d", 0.08, 0.05),
            ),
            # The sun at 02:18 UTC there.
            shadows=((138.4715, 35.943, -0.02, 1.2),),
        ),
    ),
    # The dish of 45 m.
    bare=("e1e9efaa-9774-4a55-9c66-5cf94d404935",),
    # The map has the whole campus beside the photo.
    moved=tuple(
        (building, -5.5, 4)
        for building in (
            "9f8d019d-1b8c-45ea-90c7-aa82ce89d651",
            "48d80f6d-d39e-496a-8864-c4874fdad8c2",
            "e5b738b0-ca0d-4e59-9654-7fbe2c8b062d",
            "9f452d5a-3fb2-4164-9856-c7e80b4d8959",
            "11f3740f-1174-493a-af80-10d73fdb2a47",
            "71c2a200-cd59-4052-b670-b9b0a56721a2",
            "7b06cc43-cd08-4944-bfe9-f01bb0fdc88c",
            "ea4f82bd-6736-4928-a2c0-12c97c3e8aa8",
            "e3b1fb0b-64e9-431c-8f50-9ef9b960c207",
            "23a9aad2-177d-4550-b5da-595b8cf388fc",
        )
    ),
    cones=_NOBEYAMA_DISHES.cones,
    models=_NOBEYAMA_DISHES.models,
    stood=_NOBEYAMA_DISHES.stood,
    unmapped_domes=_NOBEYAMA_DISHES.feet,
    gsi=True,
)

OKAYAMA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28540, 5041, 28548, 5048),
    flights=(
        Flight(
            2022,
            # Nobody says the day: bare trees, a few red leaves, and the shadows.
            day="2022-12-05",
            leans=(
                ("b0cf46b9-0ef4-4cc2-8bde-1b3f1391123c", 0.03, -0.1),
                ("13d586c6-dd06-419c-b2fc-e0882146eae7", 0.15, 0),
            ),
            # The sun at 03:20 UTC there.
            shadows=((133.5945, 34.5766, 0.17, 1.55),),
        ),
    ),
    moved=(
        ("d30e597b-5132-42c2-a429-ee3aeec2ac14", 0.7, -1),
        ("da5eb9f9-983d-419e-b2a8-3741e59d2139", 1, -1.6),
        ("13d586c6-dd06-419c-b2fc-e0882146eae7", 2, 0),
    ),
    # Their heights are from their shadows.
    radomes=(
        # The telescope of 1.88 m. Its dome is 20 m across, as published.
        Radome(
            "b0cf46b9-0ef4-4cc2-8bde-1b3f1391123c",
            (133.59388, 34.57715),
            across=20,
            top=22,
            roof=11,
            wall=1,
        ),
        # Seimei. The shadow ends in the wood: its height can be some metres off.
        Radome(
            "13d586c6-dd06-419c-b2fc-e0882146eae7",
            (133.596706, 34.57689),
            across=15.4,
            top=16,
            roof=8,
            wall=0.3,
        ),
        Radome(
            "d30e597b-5132-42c2-a429-ee3aeec2ac14",
            (133.593658, 34.576263),
            across=8.6,
            top=10.2,
            roof=5,
            wall=0.9,
        ),
        Radome(
            "da5eb9f9-983d-419e-b2a8-3741e59d2139",
            (133.593507, 34.574831),
            across=10,
            top=10,
            roof=3.7,
            wall=1.3,
        ),
    ),
    gsi=True,
    # Their shadows run into others, which makes them too long: the usual height.
    by_eye=(
        ("b30f310e-a407-4ef8-9eb6-9a68bb031a61", 8),
        ("519f6d27-77f0-4c21-a875-ecee5ece5e84", 8),
        ("a3aa5b0f-ba76-4268-b40b-c41c5addd7d1", 8),
        ("138a9106-d1ab-4023-b67e-0bad80eca6e4", 10),
        ("4cb4b75c-e4a4-4813-bc81-ca60e27c371f", 10),
    ),
)

KISO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28906, 4930, 28915, 4937),
    flights=(
        Flight(
            2020,
            # Nobody says the day: fresh leaves, and the shadow of the dome.
            day="2020-05-10",
            leans=(("83e3b383-e7bc-4ea4-9987-e379f3dab212", -0.15, 0.03),),
            # The sun at 06:10 UTC there.
            shadows=((137.6254, 35.7972, 1.114, 0.157),),
        ),
    ),
    radomes=(
        # The Schmidt telescope: as wide as high, as published, and by its shadow.
        Radome(
            "83e3b383-e7bc-4ea4-9987-e379f3dab212",
            (137.625417, 35.797228),
            across=16.2,
            top=16.2,
            roof=7,
            wall=1,
        ),
    ),
    gsi=True,
)

_USUDA_64M = 138.362756, 36.132416

USUDA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28973, 4898, 28982, 4906),
    flights=(
        Flight(
            2013,
            # Nobody says the days: the shadows of the dish, which looks up in both.
            day="2013-10-29",
            # A seam goes through the dish, so the offices lean another way.
            leans=(
                ("直径64mパラボラアンテナ", -0.29, -0.25),
                ("24429296-62cd-4cb9-8742-48a66bd7ca2f", 0.2, 0.05),
            ),
            # The sun at 04:25 UTC there.
            shadows=((138.3627, 36.1324, 0.87, 1.23),),
        ),
        # It ends 300 m north of the dish.
        Flight(
            2022,
            day="2022-11-10",
            leans=(
                ("直径64mパラボラアンテナ", 0.11, 0.02),
                ("24429296-62cd-4cb9-8742-48a66bd7ca2f", 0, 0.15),
            ),
            # The sun at 01:45 UTC there.
            shadows=((138.3627, 36.1324, -0.36, 1.44),),
        ),
    ),
    bare=(
        # The dish.
        "720467eb-f08d-48db-b9a3-366532fd63bc",
        # Newer than the photos, as the dish of 54 m at Misasa and what is around it.
        "5df26ee0-7f54-457c-93e1-4a62d2efbb7b",
        "9ec1f6aa-94a1-44cd-bc10-64ffe0b686d7",
        "9ffafc9f-3e5e-44aa-89f0-339cedc825e3",
        "1990404c-34d3-4e9c-ba20-e1449201b553",
        "1b262622-748b-4485-8d59-f482ec4fb0fb",
        "44a56201-b2ad-43a6-9eaf-2f2ecb04b00d",
        "4ae1a970-27bc-428d-a490-dc8dacfff9ec",
        "d09f6de6-54f5-4ec9-a865-a5ba8743922e",
        "e67c4423-6b8d-4654-824d-a5b0b6d93b6e",
    ),
    moved=(("f9af4a1c-2fcf-4ee8-bb1b-04d9e15f38f7", -0.5, 6.5),),
    # DSN's 70 m antenna stands in for it.
    models=(Model(_DSN_70M, *_USUDA_64M, height=None, heading=0, scale=64 / 70),),
    stood=(
        # The seam makes it wider in the first photo.
        Stood(2013, *_USUDA_64M, across=72, height=49),
        Stood(2022, *_USUDA_64M, across=67, height=49),
        # Its mount.
        *(
            Stood(year, *_USUDA_64M, across=28, height=height)
            for year in (2013, 2022)
            for height in (15, 31)
        ),
    ),
    gsi=True,
)

_MIZUSAWA_DISHES = _dishes(
    "Mizusawa",
    2024,
    0,
    (
        # VERA's, then the one of 10 m. Both look up.
        ((141.132584, 39.133512), 20, 11, 0, 0),
        ((141.132376, 39.133352), 10, 5.6, 0, 0),
    ),
)

MIZUSAWA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29226, 4626, 29234, 4633),
    flights=(
        Flight(
            2024,
            # Nobody says the day: the shadows are as long as at the end of July, or in
            # the middle of May.
            day="2024-07-29",
            # Of the rims of the dishes.
            leans=(
                ("Mizusawa, foot 1", -0.08, -0.19),
                ("Mizusawa, foot 2", -0.08, -0.17),
            ),
            # The sun at 00:49 UTC there.
            shadows=((141.1325, 39.1335, -0.527, 0.329),),
        ),
    ),
    # The dishes.
    bare=(
        "0a921fef-9080-44ed-a521-5ab0dc339dfb",
        "fa270c67-7412-4c8b-9f9a-d7b656e75a36",
    ),
    cones=_MIZUSAWA_DISHES.cones,
    models=_MIZUSAWA_DISHES.models,
    stood=_MIZUSAWA_DISHES.stood,
    unmapped_domes=_MIZUSAWA_DISHES.feet,
    gsi=True,
)

# The geodetic dish, as the photo has it. Its hinge is as high as those of Onsala's,
# which are the same.
_METSAHOVI_DISH = _dishes(
    "Metsähovi", 2024, 0, (((24.395041, 60.216733), 13.2, 11.4, 30, 80),)
)

_METSAHOVI_RADOME = "cd6d313c-8a71-4d76-9275-c9e0f64b1b4d"
_METSAHOVI_OPTICAL = "0f4ab8d7-88bc-4b4a-8958-13349f2e27f5"

METSAHOVI = Structures(
    # That of the state is of 2008, sparse, and lacks the main building.
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 6488, 3007, 6492, 3012),
    flights=(
        Flight(
            2024,
            # To a week, from the shadow of the radome.
            day="2024-04-20",
            # The sun at 8:40 UTC there.
            shadows=((24.3931, 60.2178, -0.66, 1.1),),
        ),
    ),
    bare=(
        # Nothing in the photo: the map has things that are gone.
        "74a63110-fee8-4d4c-9f6b-440f4702b580",
        "1b26ad42-acbb-4a5b-8b57-3f3bd4255b80",
        "f1a9c3bc-33f8-47e9-a93d-5e2757f40f3a",
        "350c6469-b4e7-43fd-be8f-a3bc0aee1db3",
        "43e36ba9-188b-40d0-a151-4a66e0d32d8f",
        "e8b86fb3-c40d-410d-b4e5-4275527da4bb",
        "464be4a2-f114-4d03-8315-35ab567f366d",  # a slab
        "c34f9a8f-6dc5-4e2c-ba88-8aed6d059deb",  # the geodetic dish, drawn below
    ),
    cones=_METSAHOVI_DISH.cones,
    radomes=(
        # From the lidar. The foot, where the ball meets it, is out of sight.
        Radome(
            _METSAHOVI_RADOME, (24.393124, 60.217801), across=20.6, top=20.1, roof=4
        ),
        Radome(_METSAHOVI_OPTICAL, (24.394492, 60.220513), across=7, top=10.8, roof=6),
        Radome(_METSAHOVI_OPTICAL, (24.394684, 60.220528), across=6, top=9.9, roof=6),
    ),
    models=_METSAHOVI_DISH.models,
    stood=_METSAHOVI_DISH.stood,
    heights=((_METSAHOVI_OPTICAL, 6),),
    moved=(
        (_METSAHOVI_RADOME, -9.4, 0.4, 21.3),
        ("506aecbe-6557-4dd1-a1f0-9054c5c29c44", -5.5, 0),
    ),
    unmapped_domes=_METSAHOVI_DISH.feet,
)

TUORLA = Structures(
    lidar="nls_laser-2009",
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 6507, 3096, 6511, 3101),
    flights=(
        Flight(
            2026,
            # To two weeks, from the shadows of the domes.
            day="2026-05-05",
            # The tower of the 1 m telescope.
            leans=(
                ("f1e5f491-62e7-4360-99ed-5f774db26ea5", 0, 0.3),
                # The hall at the motorway, from the walls that the photo shows.
                ("1e8893f8-8d31-45b1-abcf-1553683621e9", 0.08, 0.03),
            ),
            # The sun at 12:00 UTC, and 50 minutes before over the strip north of
            # 60.425, which is halfway between the two.
            shadows=((22.4455, 60.4162, 0.55, 0.92), (22.4455, 60.4338, 0.29, 0.95)),
        ),
    ),
    bare=(
        "368217f2-f186-4e3e-be23-82c984bd16b0",  # the tunnel for optics
        # Nothing in the photo.
        "049a1daf-fc5e-42eb-9192-2a7b4e666bda",
        "5cad0e52-ddc6-47da-9647-63b58b5b0992",
        "25d5a506-dcfa-47b8-886c-04ff156400d1",
        "6123d8dd-7943-41c0-b7be-4c4af61cb245",
        "b9697790-efa0-42bb-9537-b9514e8cde4d",
        # Houses that made way for the hall at the motorway.
        "16346155-80ab-4457-858d-d81622bf36b0",
        "6a39c4d2-bd8a-4377-9a33-5449495511ed",
        "ea0c3fe5-6f16-478e-9d2d-514b6527fecf",
    ),
    # Those that are as high as the lidar has them, by their shadows.
    heights=(
        ("f1e5f491-62e7-4360-99ed-5f774db26ea5", 17.1),
        ("502a460c-f967-4dd9-8976-0b171465a2d1", 11.1),
        ("8360a1be-c575-4b18-9597-064d84af0626", 10.6),
        ("223249ce-d296-404d-b15e-b37202d2bf1f", 9.6),
        ("605fb623-b9fa-49b3-bd2d-35f57e6cd400", 8.6),
        # Half under trees.
        ("26e3a7c7-377d-4f24-9d3e-1551a8394cd7", 3.5),
    ),
    # From their shadows.
    by_eye=(
        ("1e8893f8-8d31-45b1-abcf-1553683621e9", 14),
        ("Tuorla, white hall", 11),
        ("48948083-0824-4c1f-9db8-ad96f59bcd89", 4.5),
        ("449e5fec-cd92-4efa-9ffc-934d94f7b44c", 4.5),
        ("da53799b-79e3-4190-804e-b28e30b2ac6c", 5),
        ("6f0b7e7b-e070-42a2-8805-73f09e36cbcf", 4),
        ("458cb12f-316d-45e0-a92e-9e6396b14c45", 4),
        ("416dc2ed-929f-4fe6-9e74-1ebce2c5dc30", 5),
        ("fd456dfd-d0b2-4e81-a2fe-5dc6cb446bcf", 5.5),
        # Huts of 12 and 25 m² that have crowns on the map.
        ("5110ab7a-0b7d-4852-99f7-435aafed0851", 4),
        ("1053d9a5-fa23-4d7e-a908-87e9527f96e3", 3),
    ),
    # The map has it 65 m off.
    traced=(
        (
            "1e8893f8-8d31-45b1-abcf-1553683621e9",
            (
                (22.442167, 60.427298),
                (22.442310, 60.427026),
                (22.441667, 60.426936),
                (22.441749, 60.426757),
                (22.439641, 60.426482),
                (22.439398, 60.426941),
                (22.439698, 60.427029),
                (22.439786, 60.426988),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "Tuorla, white hall",
            (
                (22.441484, 60.426658),
                (22.441684, 60.426259),
                (22.440294, 60.426073),
                (22.440083, 60.426480),
            ),
        ),
    ),
    # Parts of an outline with a wing.
    unmapped_domes=(
        ("Tuorla, north dome", 22.445983, 60.416284, 6.4),
        ("Tuorla, east dome", 22.446352, 60.416182, 6.4),
    ),
    fitted=True,
    domes=True,
    overgrown=True,
)

# The dish of 32 m, with its height from the lidar and its pose from the photo.
_SODANKYLA_DISH = _dishes(
    "Sodankylä", 2024, 0, (((26.630698, 67.363751), 32, 19.7, 0, 87),)
)

SODANKYLA = Structures(
    # That of the state has a point for 1.5 m², and no roofs apart from the trees.
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 5862, 3206, 5867, 3211),
    flights=(
        Flight(
            2024,
            # To some weeks, from the shadow of the dish.
            day="2024-07-15",
            # Its rim is over the ring that it turns on.
            leans=(("Sodankylä, foot 1", 0, 0),),
            # The sun at 6:30 UTC there.
            shadows=((26.6307, 67.36375, -1.53, 0.64),),
        ),
    ),
    # The house under the dish, drawn below.
    bare=("b6d22b0e-f249-4490-84d0-422e171c0871",),
    cones=_SODANKYLA_DISH.cones,
    models=_SODANKYLA_DISH.models,
    stood=_SODANKYLA_DISH.stood,
    unmapped_domes=_SODANKYLA_DISH.feet,
)

# The three of 13 m, in the lidar as in the photo.
_INUVIK_DISHES = _dishes(
    "Inuvik",
    2021,
    0,
    (
        ((-133.554186, 68.31971), 13, 10.6, 217, 70),
        ((-133.549095, 68.319524), 13, 14.1, 319, 78),
        ((-133.543868, 68.318276), 13, 10.7, 119, 76),
    ),
)

INUVIK_STATION = Structures(
    lidar="Inuvik_UTM8_2021",
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 2789, 5466, 2793, 5470),
    flights=(Flight(2021, day="2021-07-10"),),
    cones=_INUVIK_DISHES.cones,
    radomes=(
        Radome(
            "Inuvik, radome", (-133.549783, 68.319235), across=5.2, top=5.7, roof=0.9
        ),
    ),
    models=_INUVIK_DISHES.models,
    stood=_INUVIK_DISHES.stood,
    unmapped_domes=(
        *_INUVIK_DISHES.feet,
        ("Inuvik, radome", -133.549783, 68.319235, 5.2),
    ),
    fitted=True,
)

PARANAL = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9971, 10429, 9980, 10437),
    flights=(Flight(2026, day="2026-01-13T14:36", orbit=True),),
    # Antu, Kueyen, Melipal and Yepun, then the mapped Auxiliary Telescopes: all are
    # models.
    bare=(
        "6db4d901-6e78-4c2c-81e7-858450d60224",
        "637d9758-44df-4388-ba0b-60d828f5d774",
        "cfc16bcd-e9ee-4386-982f-59edafdf4650",
        "a7318812-76ee-40b9-9ca9-d90b061e9342",
        "5e4dbd71-6d8c-480d-b749-aca42bd2a760",
        "79d5a997-1d8a-4b0a-8a9f-ae501e0d2488",
        "9a032918-dc33-4508-9729-085dbbc890b9",
        "b6fa2ccc-3fe2-496f-a0f6-77a594e565f3",
    ),
    models=(
        # The ridges of their roofs, which part light from shade in the photo, go to the
        # north-east, and that of Yepun to the north-west.
        *(
            Model("VLT enclosure.glb", lon, lat, None, heading, 1)
            for lon, lat, heading in (
                (-70.405035, -24.6276, 225),
                (-70.404814, -24.627192, 225),
                (-70.404513, -24.626853, 225),
                (-70.403978, -24.627025, 325),
            )
        ),
        # On the stations where the photo shows one.
        *(
            Model("VLT Auxiliary Telescope.glb", lon, lat, None, 0, 1)
            for lon, lat in (
                (-70.404817, -24.627823),
                (-70.404239, -24.627628),
                (-70.40488, -24.6283),
                (-70.40385, -24.62798),
            )
        ),
    ),
)

CANOPUS_HILL = Structures(
    lidar="GreaterHobartLiDAR2013",
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29800, 12089, 29806, 12094),
    # Nobody says the day: the shadow of the dome does, to some weeks.
    flights=(Flight(2022, day="2023-02-11"),),
    radomes=(
        # As the lidar has it.
        Radome(
            "915ad81a-a770-4d9e-8d15-8cd70bc079e1",
            (147.432822, -42.847445),
            across=9,
            top=8.4,
            roof=3.3,
            wall=0.6,
        ),
    ),
    fitted=True,
    hilly=True,
    domes=True,
)

# The dish of 26 m and that of AuScope, as the lidar has them. The same flights took
# the photo.
_MOUNT_PLEASANT_DISHES = _dishes(
    "Mount Pleasant",
    2013,
    2013,
    (
        ((147.440518, -42.803625), 26, 20.3, 209, 26),
        ((147.438136, -42.805576), 12, 7.2, 0, 0),
    ),
)
_VELA = 147.441694, -42.803351

MOUNT_PLEASANT = Structures(
    lidar="GreaterHobartLiDAR2013",
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29801, 12085, 29807, 12090),
    flights=(
        Flight(
            2013,
            # The lidar has the time of the week, a Sunday, and the shadows say which.
            day="2013-03-17",
            # Of the rims, from the lidar to the photo.
            leans=(
                ("Mount Pleasant, foot 1", 0.19, -0.02),
                ("Mount Pleasant, foot 2", -0.04, -0.34),
            ),
        ),
    ),
    cones=_MOUNT_PLEASANT_DISHES.cones,
    models=(
        *_MOUNT_PLEASANT_DISHES.models,
        Model(_DSN_34M, *_VELA, height=None, heading=0, scale=14 / 34),
    ),
    stood=(*_MOUNT_PLEASANT_DISHES.stood, Stood(2013, *_VELA, across=17, height=13)),
    unmapped_domes=_MOUNT_PLEASANT_DISHES.feet,
    fitted=True,
    hilly=True,
    domes=True,
)

_GREENHILL = "ad8fb458-080d-4ea2-894e-21cb0ba6781f"

GREENHILL = Structures(
    lidar=None,
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29787, 12051, 29793, 12056),
    flights=(
        Flight(
            2023,
            # Nobody says the day: the shadow of a water tank is half as long as such a
            # tank is high.
            day="2024-01-30",
            leans=((_GREENHILL, 0, 0),),
            # The sun at 01:50 UTC there.
            shadows=((147.2877, -42.4311, -0.156, -0.454),),
        ),
    ),
    # Its outline is 4 m off.
    moved=((_GREENHILL, -4.5, -3.5),),
    radomes=(
        # The telescope of 1.3 m: half a ball on a roof as high as its size says.
        Radome(
            _GREENHILL,
            (147.287687, -42.431084),
            across=6.5,
            top=8.8,
            roof=5,
            wall=0.5,
        ),
        # As high as their shadows say.
        Radome(
            "Greenhill, south-west dome",
            (147.287438, -42.431413),
            across=7.5,
            top=12,
            roof=8,
        ),
        Radome(
            "Greenhill, north-east dome",
            (147.288173, -42.430642),
            across=5.2,
            top=13.5,
            roof=10.5,
        ),
    ),
    unmapped_domes=(
        ("Greenhill, south-west dome", 147.287438, -42.431413, 7.5),
        ("Greenhill, north-east dome", 147.288173, -42.430642, 5.2),
    ),
    hilly=True,
)

_AAT = "2e8b9c06-8dd8-4d8f-9aff-6a4dbe516c2b"
_ANU_23M = "f4808ab5-9b67-4b45-b45d-d08318ba7a8d"
_UK_SCHMIDT = "2206d7c4-b044-4ce5-aee3-4c05c78d545e"
_UPPSALA_SCHMIDT = "b47c2a65-f81b-4a98-a55c-ffaeea3280fe"

SIDING_SPRING = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29949, 11036, 29955, 11040),
    flights=(
        Flight(
            2011,
            day="2011-04-24",
            # Of the dome, from the foot of its walls.
            leans=((_AAT, 0, 0.3),),
            # The sun at 03:39 UTC there.
            shadows=((149.067, -31.2755, 0.62, -1.006),),
        ),
    ),
    # That of KMTNet, built after the photo.
    bare=("7ee8bae7-ec94-4178-a44b-3fa243a4aae1",),
    moved=(
        (_AAT, 5.2, -12.7, 37),
        (_UPPSALA_SCHMIDT, 6.7, -3.4, 8),
    ),
    radomes=(
        # The published 36 m across, on walls of 26 m, and 50 m to its top.
        Radome(_AAT, (149.067293, -31.275559), across=36, top=50, roof=26, wall=6),
        # As high as its shadow says.
        Radome(
            _UK_SCHMIDT,
            (149.071126, -31.27235),
            across=16.4,
            top=17.8,
            roof=3.7,
            wall=5.9,
        ),
    ),
    # As wide and as high as published, with a flat top.
    unmapped_domes=(("SkyMapper", 149.061417, -31.272165, 6.5),),
    heights=(("SkyMapper", 11),),
    # From their shadows, the second of the Faulkes Telescope South.
    by_eye=((_ANU_23M, 12), ("eb108d9d-89cb-44aa-903b-3632d7df2ef6", 6)),
    hilly=True,
)

_MOPRA_DISH = _dishes("Mopra", 2011, 0, (((149.09963, -31.26781), 22, 12, 139, 54),))

MOPRA = Structures(
    lidar=None,
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29952, 11035, 29957, 11040),
    flights=(
        Flight(
            2011,
            day="2011-04-24",
            # Of its rim, from the middle of the ring around it.
            leans=(("Mopra, foot 1", 0.15, 0.03),),
            # The sun as at Siding Spring.
            shadows=((149.0996, -31.2678, 0.62, -1.006),),
        ),
    ),
    # The dish.
    bare=("a7b54f8f-85e8-4edb-9004-166403dbc3ed",),
    cones=_MOPRA_DISH.cones,
    models=_MOPRA_DISH.models,
    stood=_MOPRA_DISH.stood,
    unmapped_domes=_MOPRA_DISH.feet,
    hilly=True,
)

# The place of the dish of 64 m in the frames of the surveys: its tower is under it.
_PARKES_64M = 148.26351, -32.998406
_PARKES_DISHES = _dishes(
    "Parkes",
    2009,
    0,
    (
        ((148.264898, -32.998403), 18, 13.1, 0, 0),
        ((148.267787, -32.998693), 12, 7.9, 0, 0),
    ),
)

PARKES = Structures(
    lidar=None,
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29876, 11193, 29882, 11197),
    flights=(
        Flight(
            2009,
            # The survey began on 27 March. The sun was as low as in the first week of
            # May, by the shadow of the dish.
            day="2009-05-05",
            # Of the rims: it flew a kilometre high.
            leans=(
                ("316b4a5f-e5cb-45d0-82f3-c80adcf829fd", -0.2, 0.068),
                ("Parkes, foot 1", -0.07, 0.068),
                ("Parkes, foot 2", 0.19, 0.068),
            ),
            # The sun at 02:42 UTC there.
            shadows=((148.2635, -32.9984, 0.249, -1.17),),
        ),
    ),
    # The tower under the large dish.
    bare=("316b4a5f-e5cb-45d0-82f3-c80adcf829fd",),
    cones=_PARKES_DISHES.cones,
    models=(
        # Its rim is 41 m high, lower than NASA's of that size.
        Model(
            _DSN_34M,
            *_PARKES_64M,
            height=None,
            heading=0,
            scale=64 / 34,
            raised=-9.5,
        ),
        *_PARKES_DISHES.models,
    ),
    stood=(
        Stood(2009, *_PARKES_64M, across=67, height=42, dark=1.1),
        *_PARKES_DISHES.stood,
    ),
    unmapped_domes=_PARKES_DISHES.feet,
)

# From the east: the stations W4, W45, W102, W173, W195 and W392, a multiple of 15.3 m
# apart. All look at the same place.
_ATCA_DISHES = _dishes(
    "Compact Array",
    2016,
    0,
    tuple(
        ((lon, -30.3129), 22, 12, 163, 45)
        for lon in (
            149.580665,
            149.574136,
            149.565058,
            149.553751,
            149.550247,
            149.518874,
        )
    ),
)

PAUL_WILD = Structures(
    lidar=None,
    area=None,
    # The photo and what is around it.
    mapped=Box.of_tiles(14, 29991, 10948, 30001, 10954),
    flights=(
        Flight(
            2016,
            day="2016-04-26",
            # Of the rims, from the track.
            leans=(
                ("Compact Array, foot 1", -0.1, 0.15),
                ("Compact Array, foot 2", -0.22, 0.15),
                ("Compact Array, foot 3", 0.33, 0.15),
                ("Compact Array, foot 4", 0.04, 0.08),
                ("Compact Array, foot 5", 0, 0.08),
                ("Compact Array, foot 6", 0.46, 0),
            ),
            # The sun at 03:08 UTC there, and at 00:43 over the sixth.
            shadows=(
                (149.565, -30.3129, 0.419, -0.984),
                (149.5494, -30.3207, 0.419, -0.984),
                (149.5189, -30.3129, -0.474, -0.989),
            ),
        ),
    ),
    # The sixth dish.
    bare=("c6a6126e-32ad-4c39-b852-3653b84c4a5b",),
    cones=_ATCA_DISHES.cones,
    models=_ATCA_DISHES.models,
    stood=_ATCA_DISHES.stood,
    unmapped_domes=_ATCA_DISHES.feet,
)

_MOLONGLO_PARTS = tuple(number / 10 for number in range(11))

MOLONGLO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29983, 11409, 29986, 11413),
    flights=(
        Flight(
            2013,
            day="2013-09-27",
            # The line of feeds is over the middle of the mirror.
            leans=(("Molonglo, west arm 1", 0, 0),),
            # The sun at 00:07 UTC there.
            shadows=((149.4247, -35.3707, -0.601, -0.664),),
        ),
    ),
    unmapped_buildings=(
        *_cut(
            "Molonglo, west arm",
            ((149.424623, -35.370673), (149.424623, -35.370778)),
            ((149.416039, -35.370673), (149.416039, -35.370778)),
            _MOLONGLO_PARTS,
        ),
        *_cut(
            "Molonglo, east arm",
            ((149.424781, -35.370673), (149.424781, -35.370778)),
            ((149.433353, -35.370673), (149.433353, -35.370778)),
            _MOLONGLO_PARTS,
        ),
        *_cut(
            "Molonglo, north arm",
            ((149.424621, -35.370688), (149.424734, -35.370688)),
            ((149.424621, -35.363589), (149.424734, -35.363589)),
            _MOLONGLO_PARTS,
        ),
        *_cut(
            "Molonglo, south arm",
            ((149.424621, -35.370781), (149.424734, -35.370781)),
            ((149.424621, -35.377862), (149.424734, -35.377862)),
            _MOLONGLO_PARTS,
        ),
    ),
    # The rims of the mirrors, from their shadows.
    by_eye=tuple(
        (f"Molonglo, {arm} arm {number}", height)
        for arm, height in (("west", 6), ("east", 6), ("north", 5), ("south", 5))
        for number in range(1, 11)
    ),
)

SARDINIA_RADIO_TELESCOPE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17222, 4595, 17228, 4599),
    flights=(
        Flight(
            2022,
            # One of those between 14 and 23 May.
            day="2022-05-22",
            # As its rim does, which is 49 m up by its shadow.
            leans=(("596c7beb-59c0-46ea-b401-c0a414312b0c", -0.26, 0.13),),
            # The sun at 10:25 UTC there.
            shadows=((9.2452, 39.4931, -0.24, 0.335),),
        ),
    ),
    # The track of the dish.
    bare=("be18ba90-7643-4c8f-b0bb-afa7e0690c58",),
    # It looks straight up.
    models=(Model(_DSN_34M, 9.24515, 39.49307, height=None, heading=0, scale=64 / 34),),
    stood=(Stood(2022, 9.24515, 39.49307, across=68, height=53),),
)

# Its axis and how high its hinge is, as the IVS has them.
_MEDICINA_DISH = _dishes(
    "Medicina", 2023, 0, (((11.646933, 44.520492), 32, 17.6, 302, 75),)
)

MEDICINA_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17441, 4137, 17446, 4141),
    flights=(
        Flight(
            2023,
            day="2023-05-05",
            leans=(("Medicina, foot 1", -0.26, -0.2),),
            # The sun at 10:05 UTC there.
            shadows=((11.6469, 44.5205, -0.316, 0.524),),
        ),
    ),
    cones=_MEDICINA_DISH.cones,
    models=_MEDICINA_DISH.models,
    stood=_MEDICINA_DISH.stood,
    unmapped_domes=_MEDICINA_DISH.feet,
)

_CASSINI = "53530ab8-9675-4003-baf7-314a6a4bf599"

LOIANO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17412, 4161, 17418, 4165),
    flights=(
        Flight(
            2023,
            # Or the day after, or 11 July.
            day="2023-06-24",
            leans=((_CASSINI, 0, -0.1),),
            # The sun at 09:35 UTC there.
            shadows=((11.3344, 44.2591, -0.454, 0.337),),
        ),
    ),
    # The map has its shadow too.
    moved=((_CASSINI, -4.7, -2.6, 12),),
    radomes=(
        # As high as its shadow on the trees says.
        Radome(_CASSINI, (11.334408, 44.259123), across=11.2, top=22, roof=16.5),
    ),
)

# Its axis and how high its hinge is, as the IVS has them.
_NOTO_DISH = _dishes("Noto", 2022, 0, (((14.989032, 36.876043), 32, 17.5, 270, 0),))

NOTO_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17745, 4833, 17750, 4837),
    flights=(
        Flight(
            2022,
            day="2022-07-24",
            leans=(("Noto, foot 1", -0.03, 0.05),),
            # The sun at 07:55 UTC there.
            shadows=((14.989, 36.876, -0.985, 0.151),),
        ),
    ),
    # The dish.
    bare=("6c8aae7e-2be0-4b58-a524-281a6b66abbb",),
    cones=_NOTO_DISH.cones,
    models=_NOTO_DISH.models,
    stood=_NOTO_DISH.stood,
    unmapped_domes=_NOTO_DISH.feet,
)

_SERRA_91CM = "143c5a4b-dd91-47e4-bb46-885500d0cc9c"
_SERRA_ROW = "66c691a2-31a8-4145-8a0e-dc0790d4a438"

SERRA_LA_NAVE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17744, 4758, 17749, 4763),
    flights=(
        Flight(
            2022,
            # Or 23 July.
            day="2022-06-01",
            leans=((_SERRA_91CM, 0, 0),),
            # The sun at 10:15 UTC there.
            shadows=((14.9732, 37.6925, -0.182, 0.273),),
        ),
    ),
    # Three domes on one roof, a part for each.
    traced=(
        (
            _SERRA_ROW,
            (
                (14.974383, 37.69315),
                (14.974433, 37.693143),
                (14.974491, 37.693149),
                (14.974491, 37.693082),
                (14.974433, 37.693081),
                (14.974383, 37.693085),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "Serra La Nave, west part",
            (
                (14.974271, 37.693126),
                (14.974319, 37.693172),
                (14.974373, 37.693151),
                (14.974383, 37.69315),
                (14.974383, 37.693085),
                (14.974343, 37.69309),
            ),
        ),
        (
            "Serra La Nave, east part",
            (
                (14.974491, 37.693149),
                (14.974553, 37.693165),
                (14.974598, 37.693107),
                (14.974516, 37.693083),
                (14.974491, 37.693082),
            ),
        ),
    ),
    # As high as their shadows say.
    radomes=(
        Radome(_SERRA_91CM, (14.973161, 37.692465), across=10.4, top=10.2, roof=5),
        *(
            Radome(part, place, across=5.8, top=7.6, roof=2.5, wall=2.2)
            for part, place in (
                ("Serra La Nave, west part", (14.97433, 37.693124)),
                (_SERRA_ROW, (14.974436, 37.693103)),
                ("Serra La Nave, east part", (14.974545, 37.693119)),
            )
        ),
    ),
)

_GALILEO_ASIAGO = "e6b2fa0a-1fa8-4714-abf7-8fc5aca54183"
_COPERNICO = "ec4a0b2e-31c9-40b1-80a4-dd04ca957565"

ASIAGO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17430, 4014, 17439, 4020),
    flights=(
        Flight(
            2024,
            # Of the days of the sheet, the one whose shadows are as long.
            day="2024-08-30",
            leans=((_GALILEO_ASIAGO, 0, 0), (_COPERNICO, 0, 0)),
            # The sun at 08:45 and 09:10 UTC there.
            shadows=(
                (11.5264, 45.8665, -0.913, 0.697),
                (11.569, 45.8486, -0.73, 0.718),
            ),
        ),
    ),
    # As high as their shadows say.
    radomes=(
        Radome(_GALILEO_ASIAGO, (11.526412, 45.866492), across=15, top=17.7, roof=10.2),
        Radome(_COPERNICO, (11.569007, 45.848587), across=15, top=20, roof=12.5),
    ),
    # From their shadows: the Schmidt telescope, and the wing of the Copernico.
    by_eye=(
        ("e70e9362-bff0-4c43-ac06-5c1b6efd124b", 12),
        ("b64c20a6-c908-46d6-a8a6-40b9d5c6e65a", 5),
    ),
)

_MORAIS = "73fddd7e-c029-4d43-863d-922f91b5cba6"
_ZEISS = "694b3912-1ff3-48fd-abd0-b8859aa9656e"
_MARCON = "e4ea12ac-4528-4458-9797-4f3cf074e781"

PINO_TORINESE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17088, 4089, 17093, 4094),
    flights=(
        Flight(
            2024,
            # Of the days of the sheet, the one whose shadows are as long.
            day="2024-09-10",
            leans=((_MORAIS, 0, 0),),
            # The sun at 09:00 UTC there.
            shadows=((7.7651, 45.0413, -0.948, 0.816),),
        ),
    ),
    # From the map to the photo.
    moved=(
        ("536c22e3-d436-4b88-8523-e9fb67c4493f", 1, -6),
        ("cbcfe8e6-4ed4-4a10-b7ae-fa4e53ee3b1e", 0.5, -3),
        (_MORAIS, 2.4, 1.3),
        (_ZEISS, 0, -4.8),
    ),
    # As high as the shadows of the first two say. The third is like the second.
    radomes=(
        Radome(_MORAIS, (7.763448, 45.040671), across=13.4, top=8, roof=1.3),
        Radome(_ZEISS, (7.765549, 45.041571), across=5.6, top=4.8, roof=2),
        Radome(_MARCON, (7.764107, 45.040803), across=5.6, top=4.8, roof=2),
    ),
)

_CAMPO_IMPERATORE = "7d809430-95b7-4598-bd9d-952c61d9bcab"

CAMPO_IMPERATORE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17615, 4326, 17620, 4330),
    flights=(
        Flight(
            2022,
            day="2022-06-21",
            leans=((_CAMPO_IMPERATORE, 0, 0),),
            # The sun at 08:15 UTC there.
            shadows=((13.5579, 42.4442, -0.823, 0.208),),
        ),
    ),
    # A part for each dome, where the photo has them.
    traced=(
        (
            _CAMPO_IMPERATORE,
            (
                (13.557687, 42.44423),
                (13.557636, 42.444216),
                (13.557612, 42.444175),
                (13.557636, 42.444136),
                (13.557687, 42.444119),
                (13.557811, 42.444134),
                (13.557828, 42.444105),
                (13.557923, 42.444112),
                (13.557923, 42.444143),
                (13.557944, 42.444143),
                (13.557944, 42.44424),
                (13.557815, 42.444233),
            ),
        ),
    ),
    unmapped_buildings=(
        (
            "Campo Imperatore, east part",
            (
                (13.557944, 42.444288),
                (13.558179, 42.444302),
                (13.558198, 42.444258),
                (13.558208, 42.444146),
                (13.557944, 42.444143),
            ),
        ),
    ),
    # As high as their shadows say.
    radomes=(
        Radome(_CAMPO_IMPERATORE, (13.557685, 42.44418), across=10.2, top=8.5, roof=5),
        Radome(
            "Campo Imperatore, east part",
            (13.558137, 42.444206),
            across=10.8,
            top=11.4,
            roof=6,
        ),
    ),
)

# Those of 10.4 m, which came back from CARMA. All but the last look up.
_OVRO_DISHES = _dishes(
    "Owens Valley",
    2024,
    0,
    (
        *(
            ((lon, 37.233384), 10.4, 6, 0, 0)
            for lon in (-118.284128, -118.283958, -118.283731, -118.2831, -118.282836)
        ),
        ((-118.282265, 37.233385), 10.4, 6, 50, 35),
    ),
)
# The places of the DSA-110 from west to east, 5.75 m apart, that have a dish of 4.65 m,
# and those from south to north, 8.65 m apart.
_DSA_DISHES = (
    *(
        (-118.285635 + number * 0.000064884, 37.233367)
        for part in (range(20), range(33, 38), (41,), range(45, 51), range(54, 70))
        for number in part
    ),
    *((-118.283402, 37.234693 + number * 0.00007791) for number in range(35)),
)
# On mounts as high as NASA's for their size: the place, the metres across, where they
# face and how far they look down from straight up. Of 40 m, the two of 27 m, then C-BASS.
_OVRO_OWN = (
    ((-118.28272, 37.23145), 40, 81, 40),
    ((-118.294033, 37.231447), 27.4, 91, 9),
    ((-118.289225, 37.231449), 27.4, 149, 3),
    ((-118.283388, 37.233251), 6.1, 158, 11),
)
_OVRO_VLBA = _vlba_dish((-118.27706, 37.231617), {2024: (182, 30)})

OWENS_VALLEY = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 5612, 4799, 5622, 4806),
    # As high as the strips are wide, as at Lick.
    flights=(
        Flight(2024, Seams("2024_California_Image_Dates", _CALIFORNIA), height_km=3),
        Flight(2022, Seams("Seamlines_ca06_2022", _CALIFORNIA), height_km=3, cost=0.3),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=5,
            cost=0.6,
        ),
    ),
    # The dishes, which turn.
    bare=(
        "88b05211-4dad-41aa-9179-73c4cb499b6d",
        "99474bfc-4e4a-4590-9d8e-20087a40c0c4",
        "0fedb228-1979-42c0-8a74-606d3d134fda",
    ),
    cones=_OVRO_DISHES.cones,
    models=(
        *(
            Model(
                _DSN_34M,
                *place,
                height=None,
                heading=facing,
                scale=across / 34,
                tip=tip,
            )
            for place, across, facing, tip in _OVRO_OWN
        ),
        *_OVRO_VLBA.models,
        *_OVRO_DISHES.models,
        *(
            Model(_DSN_34M, *place, height=None, heading=0, scale=4.65 / 34)
            for place in _DSA_DISHES
        ),
    ),
    stood=(
        *(
            spot
            for place, across, facing, tip in _OVRO_OWN
            for spot in _tipped(
                2024, place, across, across / 2, 0.29 * across, facing, tip
            )
        ),
        *_OVRO_VLBA.stood,
        *_OVRO_DISHES.stood,
        # In the other years they can face any way.
        *(
            Stood(year, *place, 1.2 * across + 2, 1.1 * across + 1)
            for year in (2022, 2020, 2018)
            for place, across in (
                *((place, across) for place, across, *_ in _OVRO_OWN),
                ((-118.27706, 37.231617), 25),
                *(((dish.lon, dish.lat), 10.4) for dish in _OVRO_DISHES.models),
            )
        ),
        *(
            Stood(year, *place, across=6, height=6)
            for year in (2024, 2022, 2020, 2018)
            for place in _DSA_DISHES
        ),
    ),
    unmapped_domes=_OVRO_DISHES.feet,
)

# The axis of the dish of 70 m, where it faces and how far it looks down.
_DSS_14 = (-116.889535, 35.425903), 125, 36
# The others: the axis, the metres across, where they face and how far they look down.
_GOLDSTONE_DISHES = (
    ((-116.887173, 35.421847), 34, 78, 6),  # DSS-15
    ((-116.874785, 35.339883), 34, 199, 21),  # DSS-24
    ((-116.875348, 35.337605), 34, 217, 35),  # DSS-25
    ((-116.873007, 35.335682), 34, 217, 36),  # DSS-26
    ((-116.794443, 35.247146), 34, 1, 7),  # DSS-13
    ((-116.776672, 35.238276), 34, 63, 13),  # DSS-27
    ((-116.778865, 35.238267), 34, 23, 10),  # DSS-28
    ((-116.794911, 35.247682), 26, 89, 0),  # the older DSS-13
    ((-116.849407, 35.389469), 26, 18, 3),  # DSS-11
    ((-116.873655, 35.341542), 26, 76, 3),  # DSS-16
)

GOLDSTONE = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 5740, 4963, 5757, 4987),
    # The first from how far the dishes of 34 m lean, the others as high as their strips
    # are wide.
    flights=(
        Flight(2024, Seams("2024_California_Image_Dates", _CALIFORNIA), height_km=3.8),
        Flight(2022, Seams("Seamlines_ca06_2022", _CALIFORNIA), height_km=3, cost=0.3),
        Flight(
            2020,
            Seams("2020_California_Image_Dates", _CALIFORNIA),
            height_km=5,
            cost=0.5,
        ),
        Flight(
            2018,
            Seams("2018_California_Image_Dates", _CALIFORNIA),
            height_km=5,
            cost=0.6,
        ),
    ),
    bare=(
        "cdc03b55-0237-4aca-b6c3-39ad46065288",  # DSS-14
        "ca2f3941-560a-46c8-99ad-99ed4053c08e",  # DSS-15
        "b141057a-1ffd-4b80-b851-7e74d2a63726",  # DSS-24
        "92ed54fb-31f1-4bc1-9abc-f93b82ceba5c",  # DSS-25
        "6f4f8608-9026-459e-8bd2-c0207d11e0a1",  # DSS-26
        "ff5f95a3-5b57-4434-a529-4b0af46512ac",  # DSS-13
        "2f68347a-eeac-4fa2-bde9-5646560b4a3f",  # DSS-27
        "78a80d41-df5b-4464-8227-794465317dd1",  # DSS-28
        "9685e6ab-22bb-425c-a891-55cbee87f621",  # the older DSS-13
        "74261921-19d8-4631-b304-89c55ceb198d",  # DSS-11
        "a311016a-c857-44ac-ba92-a68e6e3e90b8",  # DSS-16
    ),
    models=(
        Model(
            _DSN_70M,
            *_DSS_14[0],
            height=None,
            heading=_DSS_14[1] - 90,
            scale=1,
            tip=_DSS_14[2],
        ),
        *(
            Model(
                _DSN_34M,
                *place,
                height=None,
                heading=facing,
                scale=across / 34,
                tip=tip,
            )
            for place, across, facing, tip in _GOLDSTONE_DISHES
        ),
    ),
    stood=(
        *_tipped(2024, _DSS_14[0], 70.2, 33.1, 19.7, *_DSS_14[1:]),
        *(
            spot
            for place, across, facing, tip in _GOLDSTONE_DISHES
            for spot in _tipped(
                2024, place, across, 0.53 * across, 0.29 * across, facing, tip
            )
        ),
        # In the other years they can face any way.
        *(
            Stood(year, *place, 1.2 * across + 2, 1.1 * across + 1)
            for year in (2022, 2020, 2018)
            for place, across in (
                (_DSS_14[0], 70),
                *((place, across) for place, across, *_ in _GOLDSTONE_DISHES),
            )
        ),
    ),
    hilly=True,
)

BISEI = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28535, 5032, 28543, 5039),
    flights=(
        Flight(
            2022,
            # Nobody says the day: the shadows are as long as then.
            day="2022-12-15",
            leans=(("Bisei, dome of 1 m", -0.08, 0.04),),
            # The sun at 04:01 UTC there.
            shadows=((133.545, 34.672, 0.473, 1.642),),
        ),
    ),
    # Their shadows run into woods, which makes them too long: the usual height.
    by_eye=(
        ("3655ae6a-dec5-486a-b36e-1cd7cab94445", 8),
        ("c3e21e8c-2094-452b-9ae2-408fa7aa9936", 8),
        ("66311cf0-7b5b-4ab2-a25d-af74e1ed7f0b", 8),
        ("gsi-133.537026-34.669770", 8),
        ("63ac0e75-e751-4743-ab57-94d115e8ea82", 8),
        ("e54682cf-a2a1-432f-96a9-f331c66f4a05", 8),
    ),
    # Their heights are from their shadows, to 2 m.
    radomes=(
        # The telescope of 1 m of the Spaceguard Center.
        Radome(
            "Bisei, dome of 1 m",
            (133.54424, 34.67238),
            across=5.7,
            top=12.3,
            roof=7,
            wall=2,
        ),
        # That of 101 cm of the Bisei Astronomical Observatory.
        Radome(
            "ea41a7f6-911e-4985-bfd0-7396a1fcd960",
            (133.545251, 34.671832),
            across=5.7,
            top=9.3,
            roof=5,
            wall=1,
        ),
    ),
    unmapped_domes=(("Bisei, dome of 1 m", 133.54424, 34.67238, 7.9),),
    gsi=True,
    hilly=True,
)

GUNMA_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29029, 4857, 29037, 4864),
    flights=(
        Flight(
            2016,
            # Nobody says the day: the shadows are as long as then.
            day="2016-10-10",
            # The towers beside the domes, which show their west walls.
            leans=(
                ("0f87b189-edd4-433a-98ad-290cc6a93a60", 0.08, 0.03),
                ("75931663-380a-468f-bf5a-bca153593960", 0.04, 0.03),
            ),
            # The sun at 03:40 UTC there.
            shadows=((138.9733, 36.597, 0.426, 0.955),),
        ),
    ),
    # Their heights are from their shadows, to 2 m.
    radomes=(
        # The telescope of 1.5 m.
        Radome(
            "aaa29020-c591-4d98-b657-0f9bf8d3fceb",
            (138.97316, 36.596745),
            across=11.7,
            top=15,
            roof=8,
            wall=1,
        ),
        Radome(
            "Gunma, dome of 65 cm",
            (138.973552, 36.596906),
            across=8.5,
            top=13.5,
            roof=8,
            wall=1,
        ),
    ),
    unmapped_domes=(("Gunma, dome of 65 cm", 138.973552, 36.596906, 8.5),),
    gsi=True,
    hilly=True,
    # Its shadow runs into the wood, which makes it too long: the usual height.
    by_eye=(("0e83f93c-6f76-4f3e-b621-695e604de84d", 8),),
)

_KASHIMA_DISH = _dishes(
    "Kashima",
    2024,
    0,
    (((140.663056, 35.953882), 7.6, 7.3, 0, 0),),
)

KASHIMA_SPACE_TECHNOLOGY_CENTER = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29183, 4915, 29191, 4922),
    flights=(
        Flight(
            2024,
            # Nobody says the day: the shadows are as long as then.
            day="2024-09-21",
            leans=(("Kashima, foot 1", 0, -0.2),),
            # The sun at 04:10 UTC there.
            shadows=((140.663, 35.954, 0.57, 0.71),),
        ),
    ),
    radomes=(
        # From its shadow, to 2 m.
        Radome(
            "gsi-140.662742-35.953697",
            (140.662753, 35.953694),
            across=8.4,
            top=9.2,
            roof=5,
        ),
    ),
    cones=_KASHIMA_DISH.cones,
    models=_KASHIMA_DISH.models,
    stood=_KASHIMA_DISH.stood,
    unmapped_domes=_KASHIMA_DISH.feet,
    gsi=True,
)

NAYORO_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29348, 4149, 29357, 4156),
    flights=(
        Flight(
            2016,
            # Nobody says the day: the shadows are as long as then.
            day="2016-09-01",
            leans=(("44b3255a-519f-4519-aba1-87eb975bfb01", -0.08, 0.12),),
            # The sun at 04:00 UTC there.
            shadows=((142.4828, 44.374, 0.503, 0.715),),
        ),
    ),
    moved=(("44b3255a-519f-4519-aba1-87eb975bfb01", -1.5, -1),),
    # Their heights are from their shadows, to 2 m.
    radomes=(
        Radome(
            "Nayoro, west dome",
            (142.482489, 44.374095),
            across=10.2,
            top=11.3,
            roof=4,
            wall=2.2,
        ),
        Radome(
            "44b3255a-519f-4519-aba1-87eb975bfb01",
            (142.48308, 44.373985),
            across=9.8,
            top=11,
            roof=5,
            wall=1,
        ),
    ),
    unmapped_domes=(("Nayoro, west dome", 142.482489, 44.374095, 10.2),),
    gsi=True,
)

_OKINAWA_DISHES = _dishes(
    "Okinawa Station",
    2023,
    0,
    (
        ((127.901759, 26.498282), 18.4, 9.6, 0, 0),
        ((127.900442, 26.498195), 10.4, 5.6, 0, 0),
    ),
)

OKINAWA_STATION = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28022, 5776, 28029, 5783),
    flights=(
        Flight(
            2023,
            # Nobody says the day: the shadows are as long as then.
            day="2023-10-18",
            leans=(("Okinawa, ball 1", 0.09, -0.05),),
            # The sun at 00:10 UTC there.
            shadows=((127.902, 26.499, -1.31, 0.837),),
        ),
    ),
    # Gone in the photo, and one that is far larger than what stands there.
    bare=(
        "gsi-127.903715-26.499581",
        "gsi-127.903627-26.499614",
        "gsi-127.903738-26.499718",
        "gsi-127.903492-26.499869",
        "gsi-127.901615-26.498541",
    ),
    # Balls on legs, as high as their shadows are long.
    radomes=(
        Radome(
            "Okinawa, ball 1",
            (127.903859, 26.499602),
            across=14,
            top=14.6,
            roof=1,
        ),
        Radome(
            "Okinawa, ball 2",
            (127.902599, 26.499376),
            across=14,
            top=15.3,
            roof=1.7,
        ),
    ),
    cones=_OKINAWA_DISHES.cones,
    models=_OKINAWA_DISHES.models,
    stood=_OKINAWA_DISHES.stood,
    unmapped_domes=(
        ("Okinawa, ball 1", 127.903859, 26.499602, 9),
        ("Okinawa, ball 2", 127.902599, 26.499376, 9),
        *_OKINAWA_DISHES.feet,
    ),
    gsi=True,
    hilly=True,
    # Three storeys on the shore: its shadow runs into the trees.
    by_eye=(("d9b9cbd4-89df-4f83-aa1a-2354b50e4204", 11),),
)

_IRIKI_DISH = _dishes(
    "Iriki",
    2023,
    0,
    (((130.439886, 31.747893), 20, 11, 177, 74),),
)

VERA_IRIKI = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 28253, 5298, 28260, 5305),
    flights=(
        Flight(
            2023,
            # Nobody says the day: the shadows are as long as then.
            day="2023-07-25",
            leans=(("Iriki, foot 1", -0.1, 0),),
            # The sun at 07:43 UTC there.
            shadows=((130.44, 31.748, 1.631, -0.141),),
        ),
    ),
    bare=("d3d455c5-a4ed-422c-bb34-818f9798055f",),  # the dish, which turns
    radomes=(
        # The telescope of 1 m of Kagoshima University. From its shadow, to 2 m.
        Radome(
            "2fb9def4-69f2-49c7-bb50-f70aee1ce576",
            (130.440396, 31.749093),
            across=7.9,
            top=9,
            roof=3.2,
            wall=1.8,
        ),
    ),
    cones=_IRIKI_DISH.cones,
    models=_IRIKI_DISH.models,
    stood=_IRIKI_DISH.stood,
    unmapped_domes=_IRIKI_DISH.feet,
    gsi=True,
    hilly=True,
)

_ISHIGAKIJIMA_DISH = _dishes(
    "VERA Ishigakijima",
    2015,
    0,
    (((124.170992, 24.41218), 20, 11, 126, 76),),
)

VERA_ISHIGAKIJIMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 27682, 5966, 27690, 5973),
    flights=(
        Flight(
            2015,
            # Nobody says the day: the shadows are as long as then.
            day="2015-09-08",
            leans=(("VERA Ishigakijima, foot 1", 0, 0),),
            # The sun at 06:46 UTC there.
            shadows=((124.171, 24.4122, 1.074, 0.288),),
        ),
    ),
    moved=(
        ("0d5e05a6-85dc-4009-bafa-68f5a14586df", 1.4, -0.9),
        ("b3869cb3-929d-427f-ae05-600c0c4b02b2", 1.1, -1.7),
        ("f6cea356-b979-4c2b-bf02-285aaea10c5d", 2.1, -2.2),
    ),
    cones=_ISHIGAKIJIMA_DISH.cones,
    models=_ISHIGAKIJIMA_DISH.models,
    stood=_ISHIGAKIJIMA_DISH.stood,
    unmapped_domes=_ISHIGAKIJIMA_DISH.feet,
    gsi=True,
    hilly=True,
)

ISHIGAKIJIMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 27679, 5970, 27687, 5976),
    flights=(
        Flight(
            2015,
            # As at the VERA station.
            day="2015-09-08",
            leans=(("7f600e84-573f-4910-a48c-ab64cc92103c", 0, 0),),
            # The sun at 06:46 UTC there.
            shadows=((124.1393, 24.3733, 1.074, 0.288),),
        ),
    ),
    moved=(("7f600e84-573f-4910-a48c-ab64cc92103c", 0, -1.2),),
    radomes=(
        # From its shadow, to 2 m.
        Radome(
            "7f600e84-573f-4910-a48c-ab64cc92103c",
            (124.139301, 24.373287),
            across=9.5,
            top=10.5,
            roof=4.5,
            wall=1.2,
        ),
    ),
    gsi=True,
    hilly=True,
)

_OGASAWARA_DISH = _dishes(
    "VERA Ogasawara",
    2013,
    0,
    (((142.216617, 27.091818), 20, 11, 0, 0),),
)

VERA_OGASAWARA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 29325, 5722, 29332, 5729),
    flights=(
        Flight(
            2013,
            # Nobody says the day: the shadows are as long as then.
            day="2013-09-25",
            leans=(("VERA Ogasawara, foot 1", 0.1, 0),),
            # The sun at 00:13 UTC there.
            shadows=((142.2166, 27.0918, -0.721, 0.534),),
        ),
    ),
    cones=_OGASAWARA_DISH.cones,
    models=_OGASAWARA_DISH.models,
    stood=_OGASAWARA_DISH.stood,
    unmapped_domes=_OGASAWARA_DISH.feet,
    bare=("3f215aef-ad35-407d-b10c-747db8640d3b",),  # the dish, which turns
    gsi=True,
    hilly=True,
)

# The largest, as high as their shadows say. Some fifty smaller ones are only in the
# photo.
_FUCINO_DISHES = _dishes(
    "Fucino",
    2022,
    0,
    (
        ((13.598, 41.976642), 30, 15.5, 197, 54),
        ((13.599473, 41.976461), 32, 16.6, 229, 65),
        ((13.599723, 41.981701), 32, 16.6, 140, 53),
        ((13.601228, 41.981719), 28, 18.7, 118, 71),
        ((13.603074, 41.981026), 18.5, 9.4, 172, 50),
        ((13.604023, 41.980517), 18.5, 9.8, 119, 74),
        ((13.602602, 41.981659), 17.5, 8.9, 155, 53),
        ((13.603082, 41.980518), 14.2, 7.2, 116, 75),
    ),
)

FUCINO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17619, 4368, 17624, 4373),
    flights=(
        Flight(
            2022,
            # Or the day before.
            day="2022-06-20",
            leans=(("Fucino, foot 2", 0, -0.2), ("Fucino, foot 6", 0, -0.2)),
            # The sun at 07:35 UTC there.
            shadows=((13.6, 41.978, -1.084, 0.109),),
        ),
    ),
    # Dishes: those below, and three that are only in the photo.
    bare=(
        "aea8bb58-ed34-4024-a6ed-5bd165b1c950",
        "9453dad2-e75a-4244-b06c-789bac83f7aa",
        "ec8bcc68-6f0e-4c12-8246-c8d49029e6bd",
        "e97a052c-c739-4bbd-850e-173669842a5a",
        "48abb051-1e52-422f-b54b-c8a133059a1a",
        "b1497aee-c589-48ec-9b48-e0f776eb1f5e",
        "2d9de7c6-b08b-40ef-a60b-92551bd6532a",
        "f4ee6930-d5fe-4687-bd5a-d5d7dc11881c",
    ),
    cones=_FUCINO_DISHES.cones,
    models=_FUCINO_DISHES.models,
    stood=_FUCINO_DISHES.stood,
    unmapped_domes=_FUCINO_DISHES.feet,
)

# Its hinge as high as the IVS has it.
_MATERA_DISH = _dishes("Matera", 2013, 0, (((16.704016, 40.649523), 20, 13.5, 0, 0),))

MATERA_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 17901, 4489, 17907, 4494),
    flights=(
        Flight(
            2013,
            # Flown from April to September: the grass is dry, and the shadow of the
            # dish as long.
            day="2013-07-20",
            leans=(("Matera, foot 1", 0.61, 0.36),),
            # The sun at 08:55 UTC there.
            shadows=((16.704, 40.6495, -0.578, 0.305),),
        ),
    ),
    # The dish.
    bare=("290dc082-9a26-4800-9936-5a254b1d8dc7",),
    cones=_MATERA_DISH.cones,
    models=_MATERA_DISH.models,
    stood=_MATERA_DISH.stood,
    unmapped_domes=_MATERA_DISH.feet,
)

PIERRE_AUGER = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 10047, 11417, 10052, 11422),
    flights=(
        Flight(
            2014,
            # Nobody says the day: the poplars are yellow.
            day="2014-05-10",
            leans=(("4965d323-5270-4c16-8a25-c644cebd43e4", 0, 0),),
            # The sun at 17:10 UTC there.
            shadows=((-69.5849, -35.4634, 0.247, -1.346),),
        ),
    ),
    # Their shadows run into others, which makes them too long: the usual height.
    by_eye=(("7ea9d920-a0f7-4d22-854b-df50c3723b7c", 8),),
)

EXTREMELY_LARGE_TELESCOPE = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9991, 10426, 9998, 10433),
    flights=(Flight(2026, day="2026-01-13T14:36", orbit=True),),
    # The dome on its pier, with the figures of ESO.
    radomes=(
        Radome(
            "121930cb-84a9-4c20-9e7a-85522752744c",
            (-70.1916, -24.58928),
            across=93,
            top=80,
            roof=11,
        ),
    ),
)

CHAJNANTOR = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 10210, 10278, 10225, 10292),
    flights=(Flight(2026, day="2026-05-27T14:19", orbit=True),),
    # APEX and the mapped antenna of ALMA.
    bare=(
        "4f9b3dd7-fa31-4360-8499-5cd4d80d8d8e",
        "cdf8f94b-adb0-412b-905b-8fd0417da245",
    ),
    models=(
        # ALMA's antennas of 12 m where the photo shows them, and APEX, one of their
        # prototypes.
        *(
            Model("ALMA antenna.glb", lon, lat, None, 0, 1)
            for lon, lat in (
                (-67.760134, -23.027333),
                (-67.759160, -23.005830),
                (-67.758359, -23.025783),
                (-67.758010, -23.028132),
                (-67.757549, -23.031753),
                (-67.757527, -23.029581),
                (-67.756701, -23.024345),
                (-67.756406, -23.029227),
                (-67.756374, -23.027274),
                (-67.755961, -23.029817),
                (-67.755773, -23.028572),
                (-67.755735, -23.030825),
                (-67.755532, -23.032392),
                (-67.755435, -23.029506),
                (-67.755253, -23.027607),
                (-67.755194, -23.028111),
                (-67.755188, -23.029736),
                (-67.755183, -23.030176),
                (-67.755135, -23.028873),
                (-67.755097, -23.026550),
                (-67.755022, -23.027381),
                (-67.754979, -23.029763),
                (-67.754967, -23.028719),
                (-67.754942, -23.028261),
                (-67.754904, -23.027642),
                (-67.754845, -23.030332),
                (-67.754818, -23.028578),
                (-67.754743, -23.029119),
                (-67.754661, -23.029246),
                (-67.754609, -23.028411),
                (-67.754580, -23.029862),
                (-67.754580, -23.029719),
                (-67.754555, -23.028089),
                (-67.754453, -23.030477),
                (-67.754378, -23.029586),
                (-67.754314, -23.028894),
                (-67.754303, -23.028647),
                (-67.754199, -23.029044),
                (-67.754126, -23.025450),
                (-67.754110, -23.029677),
                (-67.754035, -23.029334),
                (-67.753531, -23.028105),
                (-67.753397, -23.030342),
                (-67.753348, -23.029581),
                (-67.752946, -23.027129),
                (-67.752849, -23.032317),
                (-67.752345, -23.030670),
                (-67.752345, -23.029554),
                (-67.751691, -23.027859),
                (-67.751127, -23.022280),
                (-67.750655, -23.026019),
                (-67.750092, -23.033615),
                (-67.747925, -23.028588),
            )
        ),
        # Those of 7 m.
        *(
            Model("ALMA antenna.glb", lon, lat, None, 0, 7 / 12)
            for lon, lat in (
                (-67.755020, -23.027759),
                (-67.755003, -23.027900),
                (-67.754955, -23.028044),
                (-67.754933, -23.027844),
                (-67.754861, -23.027891),
                (-67.754856, -23.028073),
                (-67.754856, -23.027800),
                (-67.754751, -23.027689),
                (-67.754737, -23.027847),
            )
        ),
    ),
)

CERRO_TOLOLO = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9935, 10934, 9943, 10941),
    flights=(Flight(2025, day="2025-11-17T14:38", orbit=True),),
    bare=("d08f3495-b7d5-47b9-8859-9914939af5f2",),  # the Blanco Telescope, a model
    models=(
        Model("Víctor M. Blanco Telescope.glb", -70.806499, -30.169684, None, 90, 1),
    ),
)

CERRO_PACHON = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9940, 10940, 9949, 10948),
    flights=(Flight(2025, day="2025-11-17T14:38", orbit=True),),
    # Gemini South, SOAR and the Rubin Observatory, each with its building: models.
    bare=(
        "20dfdbbd-484a-45f8-8892-10caab013da3",
        "13f3077f-132b-4df3-915f-871e348a956a",
        "3de3f145-eaf0-46e8-ba13-6c09a02a019d",
        "919f9cd7-5734-47a2-8f6f-30b8a6da1253",
        "499aa7a9-53e0-4dcc-b239-7363198ee87a",
        "c531a4c3-cc29-4262-82c5-26f4e2f654c9",
    ),
    unmapped_domes=(("Rubin Auxiliary Telescope", -70.74768, -30.2447, 9),),
    # Turned as their buildings are on the map.
    models=(
        Model("Gemini South.glb", -70.736553, -30.240703, None, 270, 1),
        Model("SOAR telescope.glb", -70.733531, -30.237789, None, 233, 1),
        Model("Vera C. Rubin Observatory.glb", -70.749444, -30.244587, None, 238, 1),
    ),
)

LA_SILLA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9941, 10828, 9954, 10858),
    flights=(Flight(2026, day="2026-12-25T14:35", orbit=True),),
    # The 3.6 m telescope and the NTT, with the figures of ESO.
    radomes=(
        Radome(
            "5b1128cb-4bc0-4e30-9ce6-79b7209cdc86",
            (-70.731712, -29.260982),
            across=31.1,
            top=41.2,
            roof=25.6,
        ),
    ),
    heights=(("5458ce07-933f-451a-be2a-191f88e8c054", 18),),
)

CTAO_SOUTH = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9979, 10435, 9987, 10442),
    flights=(Flight(2026, day="2026-01-13T14:36", orbit=True),),
)

EL_SAUCE = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9939, 10962, 9946, 10969),
    flights=(Flight(2025, day="2025-11-17T14:38", orbit=True),),
)

EL_LEONCITO = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 10072, 11082, 10080, 11089),
    flights=(Flight(2024, day="2024-10-20T14:51", orbit=True),),
)

LLAMA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 10329, 10390, 10336, 10397),
    flights=(Flight(2026, day="2026-12-14T14:21", orbit=True),),
    # Of the kind of ALMA's, 12 m across.
    models=(Model("ALMA antenna.glb", -66.47537, -24.19209, None, 0, 1),),
)

IAR = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 11087, 11362, 11095, 11369),
    flights=(Flight(2026, day="2026-12-22T13:40", orbit=True),),
    bare=(
        "3239379a-7a8c-4b87-9b9a-3fad333a0cf3",
        "3bce1bcc-1716-416b-80e9-85e490afaef5",
    ),
    # Both are 30 m across and face up in the photo.
    models=tuple(
        Model(_DSN_34M, lon, lat, None, 0, 30 / 34)
        for lon, lat in ((-58.139828, -34.866374), (-58.139826, -34.867449))
    ),
)

CORDOBA_GROUND_STATION = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 10512, 11057, 10520, 11064),
    flights=(Flight(2026, day="2026-04-30T14:02", orbit=True),),
)

BOSQUE_ALEGRE = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 10504, 11064, 10512, 11071),
    flights=(Flight(2026, day="2026-04-30T14:02", orbit=True),),
)

ITAPETINGA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 12142, 10298, 12149, 10305),
    flights=(Flight(2026, day="2026-05-07T12:56", orbit=True),),
)

PICO_DOS_DIAS = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 12231, 10239, 12238, 10246),
    flights=(Flight(2025, day="2025-07-06T13:11", orbit=True),),
)

SANTIAGO_PELDEHUE = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 9947, 11206, 9955, 11212),
    flights=(Flight(2025, day="2025-07-21T14:41", orbit=True),),
)

SONEAR = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 12303, 10073, 12311, 10080),
    flights=(Flight(2025, day="2025-09-11T13:05", orbit=True),),
)

HIDA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28877, 4888, 28885, 4895),
    flights=(
        Flight(
            2017,
            # Nobody says the day: red leaves, and the shadows of the towers.
            day="2017-11-04",
            leans=(
                ("39efd0a1-7443-4b0f-bf8c-ed0bf63b1d3b", -0.07, -0.05),
                ("438b3e25-c165-465f-95d0-1068e0f29708", -0.07, -0.05),
            ),
            # The sun at 04:33 UTC there.
            shadows=((137.3052, 36.2521, 0.92, 1.37),),
        ),
    ),
    # The magnetic field telescope, a frame of 15 m as published.
    towers=(Tower("Hida, SMART", 15, (137.30544, 36.253282, 10), taper=0.6),),
    bare=("5ac2eadf-38cf-4a4c-a4ea-c5983aa8be71",),
    # The domeless solar telescope, as its shadow has it.
    cones=(
        Cone(
            "Hida, solar tower",
            (137.306431, 36.251625),
            sides=16,
            foot=9,
            top=3,
            start=3,
            height=22,
        ),
    ),
    unmapped_domes=(("Hida, solar tower", 137.306431, 36.251625, 9),),
    # As high as their shadows are long.
    radomes=(
        # The refractor of 65 cm, whose dome is 15 m across, as published.
        Radome(
            "39efd0a1-7443-4b0f-bf8c-ed0bf63b1d3b",
            (137.305196, 36.252043),
            across=15,
            top=22,
            roof=13.5,
            wall=1,
        ),
        # The reflector of 60 cm, on a tower of the offices.
        Radome(
            "438b3e25-c165-465f-95d0-1068e0f29708",
            (137.304797, 36.252739),
            across=7.5,
            top=21,
            roof=9.6,
            wall=7.6,
        ),
        # The flare monitor.
        Radome(
            "a3827f0c-3baa-4b5f-94f4-2fddacf832dc",
            (137.305032, 36.252551),
            across=4,
            top=7,
            roof=4,
            wall=1,
        ),
    ),
    gsi=True,
)

NORIKURA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28900, 4901, 28908, 4908),
    flights=(
        Flight(
            2021,
            # Nobody says the day: leaves as green as in that of 2020, in September.
            day="2021-09-08",
            leans=(
                ("694accac-24f9-445d-9743-57d67bbbb999", 0, 0),
                ("93095da3-533b-4d77-b571-cc35ff9e09da", 0, 0.06),
            ),
            # Under clouds: nothing has a shadow.
            shadows=((137.5525, 36.1168, 0, 0.05),),
        ),
    ),
    moved=(("694accac-24f9-445d-9743-57d67bbbb999", -1.5, 0),),
    # By their shadows of 2020, which fall on a slope: to some metres.
    radomes=(
        Radome(
            "93095da3-533b-4d77-b571-cc35ff9e09da",
            (137.552774, 36.116971),
            across=13.3,
            top=15,
            roof=6,
            wall=2.3,
        ),
        Radome(
            "Norikura, west dome",
            (137.55228, 36.116863),
            across=7,
            top=11,
            roof=4,
            wall=3.5,
        ),
    ),
    unmapped_domes=(("Norikura, west dome", 137.55228, 36.116863, 8),),
    gsi=True,
)

_TAKAHAGI_DISHES = _dishes(
    "Takahagi",
    2017,
    0,
    (
        # That in Hitachi, then that in Takahagi, as high as their shadows are long.
        ((140.692163, 36.697456), 32, 20, 138, 56),
        ((140.694782, 36.698484), 32, 20, 211, 37),
    ),
)

TAKAHAGI = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29186, 4848, 29194, 4855),
    flights=(
        Flight(
            2017,
            # Nobody says the day: the shadows of the dishes, which could also be of
            # early June.
            day="2017-07-09",
            leans=(
                ("Takahagi, foot 1", 0, 0),
                ("Takahagi, foot 2", 0, 0),
            ),
            # The sun at 00:40 UTC there.
            shadows=((140.6935, 36.698, -0.545, 0.198),),
        ),
    ),
    bare=(
        # What the dish in Takahagi stands on, and that a second time beside it.
        "gsi-140.694702-36.698479",
        "799d51cf-d0c3-4fb9-8c79-ec9b03dd959b",
    ),
    cones=_TAKAHAGI_DISHES.cones,
    models=_TAKAHAGI_DISHES.models,
    stood=_TAKAHAGI_DISHES.stood,
    unmapped_domes=_TAKAHAGI_DISHES.feet,
    gsi=True,
)

CEDUNA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28561, 11090, 28566, 11094),
    flights=(Flight(2024, day="2024-12-19T01:14", orbit=True),),
    # It is 30 m across and faces up in the photo.
    models=(Model(_DSN_34M, 133.8098, -31.86771, None, 0, 30 / 34),),
)

KATHERINE = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28410, 9498, 28415, 9502),
    flights=(Flight(2024, day="2024-10-09T01:36", orbit=True),),
    # The dish, which is 12 m across and faces up in the photo.
    bare=("71b4bdbe-bb9c-49d9-a400-dd53fbc1bbdd",),
    models=(Model(_DSN_34M, 132.15241, -14.37545, None, 0, 12 / 34),),
)

ISLAND_LAGOON = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 28841, 11046, 28846, 11050),
    flights=(Flight(2024, day="2024-10-02T01:06", orbit=True),),
)

SAN_MARCO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 20039, 8456, 20047, 8468),
    flights=(Flight(2025, day="2025-02-25T07:46", orbit=True),),
    # A dish of Malindi.
    bare=("5a44bd98-f8dc-41be-9d32-2e05dd561743",),
    # Those of 10 m and of 6 m, which face up in the photo.
    models=tuple(
        Model(_DSN_34M, lon, lat, None, 0, across / 34)
        for lon, lat, across in (
            (40.193848, -2.996383, 10),
            (40.194677, -2.996104, 10),
            (40.193709, -2.996594, 6),
        )
    ),
)

_KATSUURA_DISHES = _dishes(
    "Katsuura",
    2024,
    0,
    (
        # Their shadows give the heights: to a metre or two, as they also give the day,
        # and that of the first falls in trees.
        ((140.300535, 35.210441), 20, 11.7, 0, 0),
        ((140.298913, 35.210784), 11, 6.8, 93, 20),
        ((140.300794, 35.208918), 10, 8, 0, 0),
    ),
)

KATSUURA = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 29150, 4983, 29158, 4990),
    flights=(
        Flight(
            2024,
            # Nobody says the day: the shadows of the dishes, and the first fields
            # without their rice.
            day="2024-08-23",
            leans=(
                ("Katsuura, foot 1", 0, 0),
                ("Katsuura, foot 2", 0, 0),
                ("Katsuura, foot 3", 0, 0),
            ),
            # The sun at 06:08 UTC there.
            shadows=((140.3005, 35.2097, 1.27, 0.317),),
        ),
    ),
    bare=(
        # The dishes of 20 and 11 m.
        "e6f0fb30-de26-43d0-a2a9-aa3131ed9371",
        "a6d132e2-5edd-4aa7-8255-f61e30e44235",
        # North of the hall, where the map has it beside its place.
        "gsi-140.300803-35.209521",
    ),
    # The map has them all some metres to the north-west.
    moved=(
        ("be89197d-70c2-4f5b-9337-fb22fa27f0c2", 6, -6.8),
        ("b513ce7a-fb77-4ec5-95ca-c9d2fca8914a", 6.5, -5),
        ("221ff440-7271-421e-ae87-740326f6cd7e", 6, -6.3),
    ),
    unmapped_buildings=(
        (
            "Katsuura, north of the hall",
            (
                (140.300720, 35.209631),
                (140.300907, 35.209614),
                (140.300890, 35.209492),
                (140.300718, 35.209504),
            ),
        ),
    ),
    cones=_KATSUURA_DISHES.cones,
    models=_KATSUURA_DISHES.models,
    stood=_KATSUURA_DISHES.stood,
    unmapped_domes=_KATSUURA_DISHES.feet,
    gsi=True,
)

VANDENBERG = Structures(
    lidar="CA_CaliforniaGaps_3_B23",
    older_lidar="USGS_LPC_CA_SoCal_Wildfires_B4_2018_LAS_2019",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5400, 5025, 5410, 5047),
    flights=(Flight(2012, Seams("NAIP_2012_Seamlines", _CALIFORNIA), height_km=9.6),),
    hilly=True,
)

DAO_VICTORIA = Structures(
    lidar="hrdem_VancouverIsland",
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 5147, 3773, 5153, 3777),
    flights=(Flight(2022, day="2022-10-01T22:00", orbit=True),),
    domes=True,
)

# They look up. The axis of the first is at the height that VLBI gives it over the ground
# of ArcticDEM; the others are as the twins of Wettzell.
_NY_ALESUND_DISHES = _dishes(
    "Ny-Ålesund",
    2020,
    0,
    (
        ((11.869728, 78.929113), 20, 10.8, 0, 0),
        ((11.85475, 78.943376), 13.2, 11.8, 0, 0),
        ((11.855412, 78.942618), 13.2, 11.8, 0, 0),
    ),
)

NY_ALESUND = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=NorthCap.of_tiles(14, 5030, 3897, 5035, 3901),
    flights=(
        Flight(
            2020,
            day="2020-09-13",
            leans=(
                ("Ny-Ålesund, foot 1", 0, 0),
                ("Ny-Ålesund, foot 2", 0, 0),
                ("Ny-Ålesund, foot 3", 0, 0),
            ),
            # The sun at 11:05 UTC there.
            shadows=((11.86, 78.936, -0.06, 3.84),),
        ),
    ),
    bare=(
        # The dish of 20 m.
        "59f62924-412c-4bfa-9ad8-d9d9e5f94080",
        # The dishes of 13 m, the house and the passages between them as one.
        "cbd25404-877d-49d6-9023-d1cfd559a3ff",
    ),
    cones=_NY_ALESUND_DISHES.cones,
    models=_NY_ALESUND_DISHES.models,
    stood=_NY_ALESUND_DISHES.stood,
    unmapped_domes=_NY_ALESUND_DISHES.feet,
)

VISNJAN = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 17631, 4066, 17640, 4072),
    flights=(
        Flight(
            2020,
            # Nobody says the day: from the shadows, to some weeks. They fit April too.
            day="2020-08-20",
            leans=(("62150a8e-2ca8-4197-9cb0-dd24cdb5cf95", 0, 0),),
            # The sun at 8:42 UTC there.
            shadows=((13.7494, 45.2909, -0.85, 0.61),),
        ),
    ),
    unmapped_domes=(("Višnjan, dome", 13.749352, 45.29088, 8.5),),
)

LEARMONTH = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 26767, 10212, 26772, 10216),
    flights=(Flight(2022, day="2022-08-14T03:02", orbit=True),),
)

ALCANTARA = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 12342, 8399, 12349, 8406),
    flights=(Flight(2024, day="2024-12-17T13:26", orbit=True),),
    # The mobile tower of the VLS, as high as the launch center says.
    moved=(("2e82a2ae-580b-4ef9-be66-528c53c1cdc9", 8.5, 5.8),),
    heights=(("2e82a2ae-580b-4ef9-be66-528c53c1cdc9", 33),),
    # Slabs of its pad.
    bare=(
        "5a61fb92-9480-45f4-b09e-f1bdc0e30191",
        "f4b2c142-43fc-4754-8277-8c6ee6fc9e71",
    ),
)

KOUROU = Structures(
    lidar=None,
    area=None,
    mapped=Box.of_tiles(14, 11571, 7705, 11587, 7721),
    flights=(Flight(2023, day="2023-09-06T14:17", orbit=True),),
    # The gantry of Ariane 6 is over the pad in the photo, and parked in the map.
    moved=(("74700c4c-3ab9-4080-af1d-2fb372b1a8cf", 32.4, -141),),
    unmapped_buildings=(
        (
            "Kourou, gantry of Vega",
            (
                (-52.774984, 5.236815),
                (-52.774856, 5.236815),
                (-52.774856, 5.237109),
                (-52.774984, 5.237109),
            ),
        ),
        (
            "Kourou, gantry of Soyuz",
            (
                (-52.834561, 5.304344),
                (-52.834408, 5.304344),
                (-52.834408, 5.304606),
                (-52.834561, 5.304606),
            ),
        ),
    ),
    # As published.
    heights=(("Kourou, gantry of Vega", 50), ("Kourou, gantry of Soyuz", 53)),
    water_towers=(
        # Where the photo has them: the map is up to 20 m off.
        WaterTower(
            "Kourou, water tower of Ariane 6",
            90,
            place=(-52.790959, 5.266225),
            tank=17,
            pillar=True,
        ),
        WaterTower(
            "Kourou, water tower of Ariane 5",
            90,
            place=(-52.76666, 5.240276),
            tank=10,
            pillar=True,
        ),
    ),
    bare=(
        # The rails of Vega's gantry, and the pad of Ariane 5 without its table.
        "0717010d-c28d-4520-8021-f1ad4201297b",
        "1cdacc1d-9411-4e06-affb-bf31e7147760",
        "73b52e28-e1e0-473a-92d5-aea3be16de9b",
        # The water tower of Ariane 5 once more.
        "42da4934-500c-4f63-b400-017bf46f54cb",
    ),
    # The dish of 15 m of ESA's station.
    models=(Model(_DSN_34M, -52.80465, 5.25147, None, 0, 15 / 34),),
)

_CORDOBA = "77b56af7-00ab-430f-b65b-e17ce33dca84"

CORDOBA_OBSERVATORY = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 10538, 11049, 10543, 11054),
    flights=(
        Flight(
            2016,
            # Nobody says the day: the shadow of the lighthouse does, whose column is
            # 90 m high.
            day="2016-10-31",
            leans=((_CORDOBA, 0, 0),),
            # The sun at 13:35 UTC there.
            shadows=((-64.18205, -31.42842, -0.722, -0.246),),
        ),
    ),
    moved=((_CORDOBA, 0.6, -2.5),),
    # Its four domes, as high as the shadow of the southern one says.
    radomes=tuple(
        Radome(_CORDOBA, place, across, top=7.9 + across / 2, roof=5.5, wall=2)
        for place, across in (
            ((-64.198972, -31.419943), 6.5),
            ((-64.198604, -31.419943), 6.8),
            ((-64.198784, -31.420076), 7.2),
            ((-64.198599, -31.420068), 4.8),
        )
    ),
    by_eye=(
        # From the shadow of its roof.
        (_CORDOBA, 5.5),
        # Wide and low, among towers whose shadows pass for theirs: some storeys.
        ("d57d7bd4-fac7-49b8-a61a-3a10e96ffa4c", 12),
        ("2263d0f2-1f2a-41f0-8226-361fcb91800b", 12),
        ("7c3da7c6-bd71-4af0-9bf9-560ca6117d9a", 12),
        ("1e65b85f-13b9-4e0d-8b6e-b8cf7360b5a1", 12),
        ("fe9f0748-543a-4385-a078-9465a70f4a50", 8),
    ),
)

ENTOTO = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 19914, 7360, 19918, 7365),
    flights=(Flight(2025, day="2025-03-03T07:58", orbit=True),),
    # The dish of 7.3 m.
    bare=(
        "b530cd68-a215-4014-8de8-8d3868adb62a",
        "23c8af1b-c25a-4de5-ae9b-b3d5c0bb19bb",
    ),
    # The domes of both telescopes, where the photo has them and as wide.
    moved=(
        ("13f7b567-091f-42b2-a19a-a06278e8dfe7", 11, 0, 8),
        ("b93189f1-a748-4943-8712-7bf33976f8bb", 11, 0, 8),
    ),
    # The dishes of the ground station, which face up in the photo.
    models=tuple(
        Model(_DSN_34M, lon, lat, None, 0, across / 34)
        for lon, lat, across in (
            (38.808064, 9.108916, 7.3),
            (38.805315, 9.108769, 12),
        )
    ),
)

MAURITIUS = Structures(
    lidar=None,
    area=None,
    # The photo and a block on each side.
    mapped=Box.of_tiles(14, 21635, 10022, 21640, 10027),
    flights=(Flight(2020, day="2020-08-12T06:35", orbit=True),),
)
