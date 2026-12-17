"""Tests for the record cards and the discovery years of the kind pages."""

from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.categories import GALAXIES_SLUG, NEBULAE_SLUG
from space_map_data.constants.stars.class_basis import CANDIDATE, CONFIRMED
from space_map_data.export.extrasolar import render
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import distributions, records
from space_map_data.export.groups.distributions import Members
from space_map_data.export.groups.kind_pages import (
    KindPages,
    build_kind_pages,
    scan_metadata,
)
from space_map_data.export.names import Names, ObjectNames, central_black_hole_names
from space_map_data.export.objects.stars import GALAXY_TYPE, StarObject
from space_map_data.extrasolar.ids import encode
from space_map_data.extrasolar.tables import (
    GALAXY_LITERATURE,
    POINT_SOURCE,
    PULSAR_TABLE,
)
from tests.export.test_star_family_groups import _entities
from tests.extrasolar.export_registry import (
    Held,
    Node,
    galaxy,
    nebula,
    pulsar,
    star,
    write_registry,
)


class TestBest:
    """The best value of each page, over the objects on it."""

    def test_the_smallest_or_the_largest_wins(self):
        values = {1: 5.0, 2: 3.0, 3: 9.0}
        pages = {1: ["a", "b"], 2: ["a"], 3: ["b"]}
        assert records.best(values, pages, largest=False) == {"a": 2, "b": 1}
        assert records.best(values, pages, largest=True) == {"a": 1, "b": 3}

    def test_a_tie_goes_to_the_smaller_id(self):
        assert records.best({7: 1.0, 4: 1.0}, {7: ["a"], 4: ["a"]}, False) == {"a": 4}

    def test_an_object_on_no_page_holds_nothing(self):
        assert records.best({1: 1.0}, {}, False) == {}


class TestPageRecords:
    """Each page has its records in the order of its list."""

    def test_the_order_and_the_quantity_of_each_record(self):
        values = {"mass": {1: 2.0, 2: 9.0}, "distance": {2: 100.0}}
        pages = {1: ["p"], 2: ["p"]}
        found = records.page_records(
            values, pages, (records.MOST_MASSIVE, records.NEAREST, records.LIGHTEST)
        )
        assert found == {
            "p": [
                (records.MOST_MASSIVE, 2),
                (records.NEAREST, 2),
                (records.LIGHTEST, 1),
            ]
        }

    def test_a_page_outside_the_subtree_has_none(self):
        found = records.page_records(
            {"spin": {1: 0.1}}, {1: ["in", "out"]}, (records.FASTEST_SPIN,), {"in"}
        )
        assert found == {"in": [(records.FASTEST_SPIN, 1)]}


def test_histograms_count_each_page():
    found = records.histograms({1: 1990, 2: 1990, 3: 2001}, {1: ["a"], 2: ["a", "b"]})
    assert found == {"a": {1990: 2}, "b": {1990: 1}}


@pytest.mark.parametrize(
    ("spectral_class", "fit"),
    [
        ("DA", "h"),
        ("DAB", "h"),
        ("DB", "he"),
        ("DQ", "he"),
        ("hotDQ", "he"),
        ("DZ", "he"),
    ]
    + [("DX", "h"), (None, "h")],
)
def test_the_fit_of_a_spectral_class(spectral_class, fit):
    assert records.atmosphere(spectral_class) == fit


def test_the_angular_size_of_a_nebula():
    rows = pa.table(
        {
            "major_axis": [60.0, None, None, None],
            "radius": [5.0, 20.0, None, None],
            "area": [None, None, 3.141592653589793 / 3600**2, None],
        }
    )
    sizes = records.angular_size(rows)
    assert sizes[:3].tolist() == pytest.approx([60.0, 40.0, 2.0])
    assert sizes[3] != sizes[3]


# Distances in pc.
NEAR_WD, FAR_WD, CANDIDATE_WD = 5.0, 20.0, 10.0


def _white_dwarf(ra: float, dec: float, distance: float, spectral_type: str) -> dict:
    return star(ra, dec, parallax=1000 / distance, g=12.0, simbad=True) | {
        "simbad_sp_type": spectral_type
    }


WHITE_DWARFS = {
    0: {
        "teff_h": 25000.0,
        "mass_h": 0.6,
        "teff_he": 99999.0,
        "spectral_class": "DA",
        "class_basis": CONFIRMED,
    },
    1: {
        "teff_h": 99999.0,
        "teff_he": 18000.0,
        "mass_he": 1.1,
        "spectral_class": "DB",
        "class_basis": CONFIRMED,
    },
    # A fit with no spectral class names no record.
    2: {"teff_h": 90000.0, "mass_h": 1.3, "class_basis": CANDIDATE},
}
PULSARS = [
    pulsar(150.0, 10.0, distance=300.0, name="J1000+1000") | {"b_surface": 1e12},
    pulsar(160.0, -10.0, distance=200.0, name="J1040-1000")
    | {"distance_method": "ymw16", "period": 0.003},
    pulsar(170.0, 20.0, distance=900.0, name="J1120+2000") | {"period": 8.0},
]
BINARIES: dict[int | tuple[str, int], dict] = {
    3: {
        "x_ray_binary_source": "watchdog",
        "kind": "low-mass",
        "orbital_period": 0.3,
        "compact_mass": 1.4,
        "compact_type": "neutron star",
        "discovery_year": 1990,
    },
    4: {
        "x_ray_binary_source": "watchdog",
        "kind": "high-mass",
        "orbital_period": 0.1,
        "orbital_period_assumed": True,
        "compact_mass": 10.0,
        "discovery_year": 2001,
    },
    # A paper found its compact object to be a star.
    6: {
        "x_ray_binary_source": "watchdog",
        "kind": "high-mass",
        "orbital_period": 5.0,
        "compact_mass": 30.0,
        "compact_type": "star",
    },
}
NEBULAE = [
    nebula(10.0, 5.0, 400.0, axes=(600.0, 300.0)) | {"log_halpha_flux": -10.0},
    nebula(11.0, 5.0, 100.0, axes=(60.0, 60.0)) | {"log_halpha_flux": -9.0},
    nebula(12.0, 5.0, 50.0, axes=(6000.0, 6000.0))
    | {"adopted_low_accuracy": True, "log_halpha_flux": -8.0, "halpha_confused": True},
]
GALAXIES = [
    galaxy(20.0, 5.0, 3e6, key="near", name="Near", morphology="Sb")
    | {"stellar_mass": 1e10, "stellar_mass_source": GALAXY_LITERATURE},
    galaxy(30.0, 5.0, 8e6, key="far", name="Far", morphology="Sb")
    | {"stellar_mass": 5e10, "stellar_mass_source": GALAXY_LITERATURE},
    galaxy(40.0, 5.0, 40e6, key="beyond", name="Beyond", morphology="E")
    | {"stellar_mass": 9e11, "stellar_mass_source": GALAXY_LITERATURE},
]


# A dormant black hole in the system of a point, and one of an X-ray binary
# that is no point.
DORMANT_POINT = 5
SYSTEMS = [
    Node(
        (("held", None, "A"), ("held", None, "B")),
        point=DORMANT_POINT,
        held={
            "A": Held("Point A", {"spectral_type": "G"}, v_mag=13.8),
            "B": Held(
                None,
                {"mass": 9.6, "mass_source": "literature", "class_basis": CONFIRMED},
                class_="black hole",
            ),
        },
    ),
    Node(
        (("held", None, "A"), ("held", None, "B")),
        name="IGR J18175-1530",
        place=(274.39, -15.5, 4000.0),
        held={
            "A": Held("IGR J18175-1530 A"),
            "B": Held(
                "IGR J18175-1530 B",
                {"mass": 6.0, "mass_source": "watchdog", "class_basis": CONFIRMED},
                class_="black hole",
                sources=("watchdog",),
            ),
        },
    ),
]


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("records")
    stars = [
        _white_dwarf(30.0, 10.0, NEAR_WD, "DA2"),
        _white_dwarf(40.0, 10.0, FAR_WD, "DB3"),
        star(50.0, 10.0, parallax=1000 / CANDIDATE_WD, g=14.0),
        star(60.0, -30.0, parallax=0.5, g=12.0),
        star(70.0, -30.0, parallax=0.4, g=11.0),
        star(80.0, 30.0, parallax=2.0, g=10.0),
        star(90.0, 30.0, parallax=1.0, g=9.0),
    ]
    built = write_registry(
        tmp / "reg",
        stars,
        systems=SYSTEMS,
        pulsars=PULSARS,
        xray_binaries=BINARIES,
        white_dwarf_fits=WHITE_DWARFS,
        nebulae=NEBULAE,
        galaxies=GALAXIES,
    )
    out = tmp / "space-map-extrasolar"
    export_extrasolar(built.root, out, workers=1, cultures_dir=tmp / "none")
    return built, out


@pytest.fixture
def found(served, session):
    built, out = served
    entries = [
        StarObject(id_, name, object_type=GALAXY_TYPE)
        for id_, name in zip(built.galaxies, ("Near", "Far", "Beyond"), strict=True)
    ]
    reader = ExportReader(out / "v1" / "x")
    members = Members(reader)
    scan_metadata(reader, [members])
    names = ObjectNames(_entities({}), session)
    return built, records.build_kind_records(reader, members, entries, names)


def test_one_metadata_scan_builds_every_aggregate(served, session, monkeypatch):
    """The plots, the charts and the records come from one call."""
    _, out = served
    monkeypatch.setattr(distributions, "MIN_VALUES", 1)
    names = ObjectNames(_entities({}), session)
    kind = build_kind_pages([], [], names, out)
    assert kind.plots.files and kind.charts and kind.records.records
    assert build_kind_pages([], [], names, out / "none") == KindPages()


def test_the_walk_reads_each_row_nearest_first(served):
    _, out = served
    reader = ExportReader(out / "v1" / "x")
    walked = list(records._by_distance(reader, render.MW, lambda ids: ids >= 0))
    distances = np.concatenate([d for _, d in walked])
    assert (np.diff(distances) >= 0).all()
    assert distances.size == reader.metadata["trees"][render.MW.name]["rows"]


def test_the_walk_stops_at_its_node_limit(served, monkeypatch):
    _, out = served
    reader = ExportReader(out / "v1" / "x")
    monkeypatch.setattr(records, "NEAREST_NODES", 0)
    assert list(records._by_distance(reader, render.MW, lambda ids: ids >= 0)) == []


def _cards(kind: records.KindRecords, slug: str) -> list[tuple]:
    return [
        (card["record"], card["primary_id"], card["value"], card.get("family"))
        for card in kind.records.get(slug, [])
    ]


def _x(id_: int) -> str:
    return f"x-{id_}"


class TestCompactRecords:
    """Records of the compact pages, over every member with the value."""

    def test_white_dwarfs(self, found):
        built, kind = found
        near, far = built.ids[0], built.ids[1]
        # The DA's hydrogen fit and the DB's helium fit; the candidate's fit
        # names nothing.
        assert _cards(kind, "star-white-dwarf") == [
            ("nearest", _x(near), NEAR_WD, None),
            ("hottest", _x(near), 25000.0, None),
            ("most_massive", _x(far), 1.1, None),
        ]

    def test_pulsars(self, found):
        built, kind = found
        first, fast, slow = built.pulsars
        # The YMW16 distance of the fast pulsar places no record.
        assert _cards(kind, "star-neutron-star") == [
            ("nearest", _x(first), 300.0, None),
            ("fastest_spin", _x(fast), 0.003, None),
            ("strongest_field", _x(first), 1e8, None),
            ("slowest_spin", _x(slow), 8.0, None),
        ]

    def test_black_holes(self, found):
        built, kind = found
        dormant, binary = built.held[0, "B"], built.held[1, "B"]
        assert _cards(kind, "star-black-hole") == [
            ("most_massive", _x(dormant), 9.6, None),
            ("nearest", _x(dormant), 500.0, None),
            ("lightest", _x(binary), 6.0, None),
        ]

    def test_x_ray_binaries(self, found):
        built, kind = found
        low, high, star = built.ids[3], built.ids[4], built.ids[6]
        # The high-mass binary's period is assumed in a model, and the mass of
        # a star found in place of the compact object holds no record.
        assert _cards(kind, "star-x-ray-binary") == [
            ("shortest_orbit", _x(low), 0.3, None),
            ("most_massive_compact", _x(high), 10.0, None),
        ]
        assert _cards(kind, "star-high-mass-x-ray-binary") == [
            ("shortest_orbit", _x(star), 5.0, None),
            ("most_massive_compact", _x(high), 10.0, None),
        ]

    def test_the_root_has_the_nearest_of_each_kind(self, found):
        built, kind = found
        assert _cards(kind, "star-compact-object") == [
            ("nearest", _x(built.ids[0]), NEAR_WD, "white-dwarf"),
            ("nearest", _x(built.held[0, "B"]), 500.0, "black-hole"),
            ("nearest", _x(built.pulsars[0]), 300.0, "neutron-star"),
        ]

    def test_a_held_object_with_no_name_takes_its_system(self, found):
        built, kind = found
        dormant = _x(built.held[0, "B"])
        card = next(
            c for c in kind.records["star-black-hole"] if c["primary_id"] == dormant
        )
        assert card["name"] != str(built.held[0, "B"])
        assert kind.names["star-black-hole"][dormant].name == card["name"]


class TestOtherRecords:
    """Records of the galaxy and nebula pages."""

    def test_galaxies(self, found):
        built, kind = found
        near, far, beyond = built.galaxies
        assert _cards(kind, GALAXIES_SLUG) == [
            ("nearest", _x(near), 3e6, None),
            ("most_massive", _x(beyond), 9e11, None),
        ]
        assert _cards(kind, "galaxy-spiral") == [
            ("nearest", _x(near), 3e6, None),
            ("most_massive", _x(far), 5e10, None),
        ]
        # The nearest member of a page at any distance.
        assert _cards(kind, "galaxy-elliptical") == [
            ("nearest", _x(beyond), 40e6, None),
            ("most_massive", _x(beyond), 9e11, None),
        ]

    def test_nebulae(self, found):
        built, kind = found
        wide, bright, _ = built.nebulae
        # The third nebula's distance is of low accuracy and its H-alpha
        # confused, so it holds nothing.
        assert _cards(kind, NEBULAE_SLUG) == [
            ("nearest", _x(bright), 100.0, None),
            ("largest", _x(wide), pytest.approx(1.164, rel=1e-3), None),
            ("brightest_halpha", _x(bright), 1e-12, None),
        ]


def test_discovery_years(found):
    _, kind = found
    assert kind.discovery_histograms == {
        "star-x-ray-binary": {1990: 1, 2001: 1},
        "star-low-mass-x-ray-binary": {1990: 1},
        "star-high-mass-x-ray-binary": {2001: 1},
    }


def test_a_central_black_hole_takes_its_galaxys_name():
    names = central_black_hole_names(Names("M87", {"fr": "M 87"}))
    assert (names.name, names.get("fr")) == ("M87*", "M 87*")


class _OneTile:
    """A reader of one System tile."""

    def __init__(self, table: pa.Table) -> None:
        self._table = table

    def split(self, slug: str) -> SimpleNamespace:
        return SimpleNamespace(level=[0])

    def leaf(self, slug: str, leaf: int) -> SimpleNamespace:
        return SimpleNamespace(table=lambda: self._table)


def test_a_mass_from_a_range_holds_no_record():
    """The middle of an X-ray binary's mass range is no measured mass."""
    star = pa.struct(
        [
            ("class_basis", pa.string()),
            ("mass", pa.float32()),
            ("assumed", pa.list_(pa.string())),
        ]
    )
    table = pa.table(
        {
            "id": pa.array([1, 2], pa.int64()),
            "star": pa.array(
                [
                    [{"class_basis": CONFIRMED, "mass": 9.0, "assumed": []}],
                    [{"class_basis": CONFIRMED, "mass": 5.0, "assumed": ["mass"]}],
                ],
                pa.list_(star),
            ),
            "distance": [100.0, 200.0],
            "distance_method": ["parallax", "parallax"],
        }
    )
    reader = _OneTile(table)
    values = records._held_compact(reader)  # ty: ignore[invalid-argument-type]  # a stand-in reader
    assert values == {"mass": {1: 9.0}, "distance": {1: 100.0, 2: 200.0}}


def test_a_gaia_pulsar_with_no_timing_distance_is_placed(monkeypatch):
    """Its Point source row places it, as on its object page."""
    assert POINT_SOURCE.number is not None
    point = encode(1, POINT_SOURCE.number, 0)
    alone = encode(1, PULSAR_TABLE, 0)
    placed = []
    monkeypatch.setattr(
        records, "_placed", lambda reader, ids, groups: placed.extend(ids) or {}
    )
    timing = pa.table(
        {
            "id": pa.array([point, alone], pa.int64()),
            "distance": pa.array([None, None], pa.float64()),
            "distance_lower": pa.array([None, None], pa.float64()),
            "distance_upper": pa.array([None, None], pa.float64()),
            "distance_method": pa.array([None, None], pa.string()),
            "distance_source": pa.array([None, None], pa.string()),
        }
    )
    assert records._pulsar_distances(None, timing) == {}  # ty: ignore[invalid-argument-type]  # _placed is stubbed
    assert placed == [point]
