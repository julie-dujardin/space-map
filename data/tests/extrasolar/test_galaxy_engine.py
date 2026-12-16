import logging

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pytest

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun, Source
from space_map_data.extrasolar.galaxies.idents import PGC, SIMBAD_OID
from space_map_data.extrasolar.match import GALAXY_KIND, GalaxyMatcher
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.systems.ingest import RunResolver
from space_map_data.extrasolar.tables import ColumnGroup, TableDef
from tests.extrasolar.conftest import (
    CLAIMS,
    GAIA,
    META,
    centre,
    claim,
    gaia_rows,
    id_of,
    offset,
    straddle,
)

CELL = 6_000_321
RA, DEC = centre(CELL)
Z = 0.02
GALAXY = TableDef(
    number=4,
    slug="galaxy",
    groups=(
        ColumnGroup(
            "w1",
            (pa.field("w1", pa.float32()),),
            ("lvdb", "lvg", "hecate", "ned", "desi", "survey"),
        ),
    ),
)


def source(name: str, find_parts: bool = False) -> Source:
    return Source(
        name,
        name,
        "1",
        home=4,
        matcher=GalaxyMatcher(find_parts=find_parts),
        kind=GALAXY_KIND,
    )


LVDB, LVG, HECATE = source("lvdb"), source("lvg"), source("hecate")
NED = source("ned")
DESI = source("desi", find_parts=True)
SURVEY = Source(
    "survey",
    "survey",
    "1",
    home=4,
    matcher=GalaxyMatcher(find_parts=True, limited=True),
    kind=GALAXY_KIND,
)
WIKIDATA = Source("wikidata", "wikidata", "qid", home=4, permanent=False)


# A catalogue galaxy of semi-major axis 60″, its major axis east-west.
BIG = {"id": 1, "z": Z, "size": 60.0, "ratio": 0.5, "pa": 90.0}


def link(catalogue: tuple[str, str], id_: object) -> dict:
    return claim(*catalogue, id_)


def rows(found: list[dict]) -> pa.Table:
    """Galaxy rows: id, arcsec and angle from the centre or a place; optional
    z, size (semi-major arcsec), ratio, angle of the major axis, the largest
    redshift that a measured distance allows (limit) and that distance's
    rank, claims, links."""
    places = [
        r.get("place") or offset(RA, DEC, r.get("arcsec", 0.0), r.get("at", 0.0))
        for r in found
    ]
    floats = {
        "match_z": "z",
        "match_size": "size",
        "match_axis_ratio": "ratio",
        "match_position_angle": "pa",
        "match_z_limit": "limit",
        "match_z_limit_rank": "rank",
    }
    return pa.table(
        {
            "catalogue_id": [str(r["id"]) for r in found],
            "mint": [True] * len(found),
            "match_ra": [p[0] for p in places],
            "match_dec": [p[1] for p in places],
            "match_error": pa.array([0.5] * len(found), pa.float32()),
            **{
                column: pa.array([r.get(key) for r in found], pa.float32())
                for column, key in floats.items()
            },
            "claims": pa.array([r.get("claims") for r in found], CLAIMS),
            "links": pa.array([r.get("links") for r in found], CLAIMS),
            "twins": pa.array([r.get("twins") for r in found], pa.list_(pa.string())),
            # A value, so that each row has a table row and mints.
            "w1": pa.array([10.0] * len(found), pa.float32()),
        }
    )


@pytest.fixture
def ingest(root, backup):
    def run(passes: list[tuple[Source, pa.Table]]):
        with IngestRun.start(root, backup, (GALAXY,), META) as current:
            for found, table in passes:
                current.add(found, [table])
            return current.commit()

    return run


def counts(result, name: str) -> dict:
    return next(s for s in result.entry["sources"] if s["source"] == name)


def regions() -> tuple[tuple, tuple]:
    """Two places 0.2″ apart in neighbour regions, the lower region first."""
    places = straddle(100)

    def region(place: tuple) -> int:
        return int(
            sky.region_of(sky.cells(np.array(place[:1]), np.array(place[1:]))[0])
        )

    low, high = sorted(places, key=region)
    return low, high


def holders(root, catalogue: tuple[str, str], id_: object) -> set[int]:
    """The IDs that hold a catalogue id."""
    registry = Registry(root)
    found: set[int] = set()
    for region in registry.part_regions("xids"):
        xids = registry.read_xids(region)
        picked = pc.and_(
            pc.and_(
                pc.equal(xids["catalogue"], catalogue[0]),
                pc.equal(xids["release"], catalogue[1]),
            ),
            pc.equal(xids["catalogue_id"], str(id_)),
        )
        found |= set(xids.filter(picked)["id"].to_pylist())
    return found


class TestExtent:
    """An extended galaxy whose centre differs between two catalogues."""

    wide = GalaxyMatcher(extent_share=0.25)
    first = Source("lvdb", "lvdb", "1", home=4, matcher=wide, kind=GALAXY_KIND)
    second = Source("lvg", "lvg", "1", home=4, matcher=wide, kind=GALAXY_KIND)

    def test_a_centre_within_the_share_of_the_extent_is_the_galaxy(self, root, ingest):
        lvdb = rows([{"id": "dwarf", "z": Z, "size": 2200.0}])
        lvg = rows(
            [
                {"id": "Dwarf", "arcsec": 80, "z": Z, "size": 900.0},
                # A small neighbour at the same redshift, and a row with no
                # redshift.
                {"id": "Small", "arcsec": 120, "at": 90, "z": Z, "size": 40.0},
                {"id": "Blind", "arcsec": 100, "at": 180, "size": 900.0},
            ]
        )
        result = ingest([(self.first, lvdb), (self.second, lvg)])
        dwarf = id_of(root, self.first, "dwarf")
        assert id_of(root, self.second, "Dwarf") == dwarf
        assert id_of(root, self.second, "Small") not in (0, dwarf)
        assert id_of(root, self.second, "Blind") not in (0, dwarf)
        assert result.entry["counts"]["minted"] == 3

    def test_a_claim_joins_the_two_ids_of_a_past_ingest(self, root, ingest):
        lvdb = rows([{"id": "dwarf", "z": Z, "size": 2200.0}])
        ingest([(LVDB, lvdb), (LVG, rows([{"id": "Dwarf", "arcsec": 80, "z": Z}]))])
        first, second = id_of(root, LVDB, "dwarf"), id_of(root, LVG, "Dwarf")
        assert 0 != first != second != 0
        claimed = [claim("lvdb", "1", "dwarf")]
        lvg = rows([{"id": "Dwarf", "arcsec": 80, "z": Z, "claims": claimed}])
        result = ingest([(LVDB, lvdb), (LVG, lvg)])
        assert id_of(root, LVG, "Dwarf") == id_of(root, LVDB, "dwarf")
        assert result.entry["counts"]["merged"] == 1

    def test_a_row_with_no_extent_joins_an_extended_galaxy(self, root, ingest):
        lvdb = rows([{"id": "dwarf", "z": Z, "size": 1000.0}])
        hecate = rows([{"id": "7", "arcsec": 150, "z": Z}])
        ingest([(self.first, lvdb), (self.second, hecate)])
        assert id_of(root, self.second, "7") == id_of(root, self.first, "dwarf")


class TestLinks:
    """A link that reaches one object links the row; links never join two."""

    def test_a_link_reaches_one_object(self, root, ingest):
        lvdb = rows([{"id": "lmc", "links": [link(PGC, 17223), link(SIMBAD_OID, 9)]}])
        # Far apart, so only the link joins them.
        lvg = rows([{"id": "LMC", "arcsec": 600, "links": [link(SIMBAD_OID, 9)]}])
        result = ingest([(LVDB, lvdb), (LVG, lvg)])
        lmc = id_of(root, LVDB, "lmc")
        assert lmc != 0 and id_of(root, LVG, "LMC") == lmc
        assert Registry(root).lookup(*PGC, ["17223"])[0] == lmc
        assert counts(result, "lvg")["by_link"] == 1
        assert result.entry["counts"]["minted"] == 1

    def test_links_to_two_objects_join_nothing(self, root, ingest, caplog):
        lvdb = rows(
            [
                {"id": "a", "z": Z, "links": [link(PGC, 1)]},
                {"id": "c", "arcsec": 900, "z": Z, "links": [link(PGC, 2)]},
            ]
        )
        both = [link(PGC, 1), link(PGC, 2)]
        lvg = rows([{"id": "b", "arcsec": 0.5, "z": Z, "links": both}])
        with caplog.at_level(logging.WARNING):
            result = ingest([(LVDB, lvdb), (LVG, lvg)])
        a, c = id_of(root, LVDB, "a"), id_of(root, LVDB, "c")
        assert a != c
        # It falls to position.
        assert id_of(root, LVG, "b") == a
        assert counts(result, "lvg")["link_conflicts"] == 1
        assert result.entry["counts"]["conflicts"] == 1
        assert "keeps no link" in result.report
        assert (
            "conflicts: lvg: links reach two or more objects: 1, e.g. lvg/1/b"
            in caplog.text
        )

    def test_a_link_against_the_row_s_own_object(self, root, ingest):
        ingest(
            [
                (
                    LVDB,
                    rows(
                        [
                            {"id": "a", "links": [link(PGC, 7)]},
                            {"id": "c", "arcsec": 900},
                        ]
                    ),
                )
            ]
        )
        a, c = id_of(root, LVDB, "a"), id_of(root, LVDB, "c")
        # The catalogue id keeps c; its link reaches a.
        again = rows([{"id": "a"}, {"id": "c", "arcsec": 900, "links": [link(PGC, 7)]}])
        result = ingest([(LVDB, again)])
        assert counts(result, "lvdb")["link_conflicts"] == 1
        assert (id_of(root, LVDB, "a"), id_of(root, LVDB, "c")) == (a, c)
        assert Registry(root).lookup(*PGC, ["7"])[0] == a

    def test_a_link_against_the_row_s_own_claim(self, root, ingest):
        lvdb = rows([{"id": "a", "links": [link(PGC, 5)]}])
        # SIMBAD gives PGC 5 to a row that claims PGC 6, far from a.
        hecate = rows(
            [
                {
                    "id": 6,
                    "arcsec": 900,
                    "claims": [claim(*PGC, 6)],
                    "links": [link(PGC, 5)],
                }
            ]
        )
        result = ingest([(LVDB, lvdb), (HECATE, hecate)])
        a, row = id_of(root, LVDB, "a"), id_of(root, HECATE, 6)
        assert row not in (0, a)
        assert counts(result, "hecate")["link_conflicts"] == 1
        assert Registry(root).lookup(*PGC, ["5", "6"]).tolist() == [a, row]

    def test_a_link_adds_no_id_to_a_claimed_catalogue(self, root, ingest):
        # SIMBAD gives the row's object PGC 6 and PGC 7.
        hecate = rows(
            [
                {
                    "id": 6,
                    "claims": [claim(*PGC, 6)],
                    "links": [link(PGC, 6), link(PGC, 7), link(SIMBAD_OID, 9)],
                }
            ]
        )
        result = ingest([(HECATE, hecate)])
        row = id_of(root, HECATE, 6)
        assert counts(result, "hecate").get("link_conflicts", 0) == 0
        assert Registry(root).lookup(*PGC, ["6", "7"]).tolist() == [row, 0]
        assert Registry(root).lookup(*SIMBAD_OID, ["9"]).tolist() == [row]

    def test_two_rows_link_one_object(self, root, ingest):
        lvdb = rows([{"id": "a", "links": [link(PGC, 5)]}])
        lvg = rows(
            [
                {"id": "x", "arcsec": 300, "links": [link(PGC, 5)]},
                {"id": "y", "arcsec": 600, "links": [link(PGC, 5)]},
            ]
        )
        result = ingest([(LVDB, lvdb), (LVG, lvg)])
        a = id_of(root, LVDB, "a")
        assert id_of(root, LVG, "x") == a
        assert id_of(root, LVG, "y") not in (0, a)
        assert counts(result, "lvg")["link_conflicts"] == 1

    def test_a_source_that_is_not_permanent_has_no_links(self, root, ingest):
        lvdb = rows([{"id": "a"}])
        items = pa.table(
            {
                "catalogue_id": ["Q1"],
                "mint": [False],
                "match_ra": [RA],
                "match_dec": [DEC],
                "links": pa.array([[link(PGC, 1)]], CLAIMS),
            }
        )
        with pytest.raises(ValueError, match="not permanent"):
            ingest([(LVDB, lvdb), (WIKIDATA, items)])


class TestGalaxyPairs:
    """Survey rows against a catalogue galaxy: centre, part, behind."""

    def test_centre_part_and_behind(self, root, ingest):
        desi = rows(
            [
                {"id": "centre", "arcsec": 0.5, "z": Z},
                # Inside the ellipse along its major axis, at the same z.
                {"id": "knot", "arcsec": 40, "at": 90, "z": Z + 1e-4},
                # The same place, far behind.
                {"id": "behind", "arcsec": 40, "at": 270, "z": 0.3},
                # Off the ellipse across its minor axis.
                {"id": "outside", "arcsec": 40, "at": 0, "z": Z},
            ]
        )
        result = ingest([(HECATE, rows([BIG])), (DESI, desi)])
        galaxy = id_of(root, HECATE, 1)
        assert id_of(root, DESI, "centre") == galaxy
        assert id_of(root, DESI, "knot") == 0
        assert id_of(root, DESI, "behind") not in (0, galaxy)
        assert id_of(root, DESI, "outside") not in (0, galaxy)
        found = counts(result, "desi")
        assert (found["by_position"], found["parts"], found["new"]) == (1, 1, 2)

    def test_a_linked_row_is_no_part(self, root, ingest):
        given = [link(SIMBAD_OID, 99)]
        knot = rows([{"id": "dwarf", "arcsec": 40, "at": 90, "z": Z, "links": given}])
        result = ingest([(HECATE, rows([BIG])), (DESI, knot)])
        assert id_of(root, DESI, "dwarf") not in (0, id_of(root, HECATE, 1))
        found = counts(result, "desi")
        assert (found.get("parts", 0), found["new"]) == (0, 1)

    def test_a_centre_whose_galaxy_a_link_took_is_a_part(self, root, ingest):
        given = [link(SIMBAD_OID, 5)]
        # A galaxy with no ellipse, which a link of the pass takes.
        galaxy = rows([{"id": 1, "z": Z, "links": given}])
        desi = rows(
            [
                {"id": "named", "arcsec": 0.2, "z": Z, "links": given},
                {"id": "twin", "arcsec": 0.4, "at": 180, "z": Z},
                # One of the two rows with the link keeps it, the other none.
                {"id": "named twin", "arcsec": 0.6, "at": 90, "z": Z, "links": given},
            ]
        )
        result = ingest([(HECATE, galaxy), (DESI, desi)])
        named = {id_of(root, DESI, "named"), id_of(root, DESI, "named twin")}
        assert named == {id_of(root, HECATE, 1), 0}
        assert id_of(root, DESI, "twin") == 0
        found = counts(result, "desi")
        assert (found["parts"], found.get("new", 0)) == (2, 0)

    def test_a_pass_whose_only_claim_is_of_a_part(self, root, ingest):
        given = [claim("other", "1", "x")]
        knot = rows([{"id": "knot", "arcsec": 40, "at": 90, "z": Z, "claims": given}])
        result = ingest([(HECATE, rows([BIG])), (DESI, knot)])
        assert id_of(root, DESI, "knot") == 0
        assert counts(result, "desi")["parts"] == 1

    def test_a_second_centre_is_a_part(self, root, ingest):
        desi = rows(
            [
                {"id": "a", "arcsec": 0.3, "z": Z},
                {"id": "b", "arcsec": 0.6, "at": 180, "z": Z},
            ]
        )
        result = ingest([(HECATE, rows([BIG])), (DESI, desi)])
        assert id_of(root, DESI, "a") == id_of(root, HECATE, 1)
        assert id_of(root, DESI, "b") == 0
        assert counts(result, "desi")["parts"] == 1

    def test_the_shape_of_a_registry_galaxy_comes_from_its_row(self, root, ingest):
        ingest([(HECATE, rows([BIG]))])
        knot = rows([{"id": "knot", "arcsec": 40, "at": 90, "z": Z}])
        result = ingest([(HECATE, rows([BIG])), (DESI, knot)])
        assert counts(result, "desi")["parts"] == 1
        assert id_of(root, DESI, "knot") == 0
        # With no shape in the run the galaxy has none: the row is new.
        result = ingest([(HECATE, rows([{"id": 1}])), (DESI, knot)])
        assert counts(result, "desi")["new"] == 1

    def test_the_first_pass_with_a_value_gives_it(self, root, ingest):
        lvdb = rows([{"id": "a", "z": None, "size": 60.0}])
        hecate = rows([{"id": 1, "z": Z, "claims": [claim("lvdb", "1", "a")]}])
        knot = rows([{"id": "knot", "arcsec": 40, "at": 45, "z": Z}])
        result = ingest([(LVDB, lvdb), (HECATE, hecate), (DESI, knot)])
        # LVDB gives the size, HECATE the redshift: a circle of 60″.
        assert counts(result, "desi")["parts"] == 1

    def test_a_later_pass_gives_a_missing_extent(self, ingest):
        lvdb = rows([{"id": "a", "z": Z}])
        hecate = rows([{"id": 1, "size": 60.0, "claims": [claim("lvdb", "1", "a")]}])
        knot = rows([{"id": "knot", "arcsec": 40, "at": 45, "z": Z}])
        result = ingest([(LVDB, lvdb), (HECATE, hecate), (DESI, knot)])
        assert counts(result, "desi")["parts"] == 1

    def test_the_ellipse_comes_from_one_pass(self, ingest):
        lvdb = rows([{"id": "a", "z": Z, "size": 60.0, "ratio": 0.2}])
        circle = {"ratio": 1.0, "pa": 0.0, "claims": [claim("lvdb", "1", "a")]}
        hecate = rows([{"id": 1, **circle}])
        knot = rows([{"id": "knot", "arcsec": 40, "at": 90, "z": Z}])
        result = ingest([(LVDB, lvdb), (HECATE, hecate), (DESI, knot)])
        # LVDB's ratio with HECATE's angle would leave the knot outside.
        assert counts(result, "desi")["parts"] == 1

    def test_nan_gives_no_value(self, ingest):
        lvdb = rows([{"id": "a", "size": 60.0}])
        z = lvdb.schema.get_field_index("match_z")
        lvdb = lvdb.set_column(z, "match_z", pa.array([float("nan")], pa.float32()))
        hecate = rows([{"id": 1, "z": Z, "claims": [claim("lvdb", "1", "a")]}])
        knot = rows([{"id": "knot", "arcsec": 40, "at": 45, "z": Z}])
        result = ingest([(LVDB, lvdb), (HECATE, hecate), (DESI, knot)])
        assert counts(result, "desi")["parts"] == 1

    def test_a_part_stays_a_part_at_the_next_ingest(self, root, ingest):
        desi = rows(
            [
                {"id": "centre", "arcsec": 0.5, "z": Z},
                {"id": "knot", "arcsec": 40, "at": 90, "z": Z + 1e-4},
                {"id": "second", "arcsec": 0.6, "at": 180, "z": Z},
            ]
        )
        ingest([(HECATE, rows([BIG])), (DESI, desi)])
        # The galaxy now holds the id of the centre spectrum.
        result = ingest([(HECATE, rows([BIG])), (DESI, desi)])
        found = counts(result, "desi")
        assert (found["by_id"], found["parts"], found.get("new", 0)) == (1, 2, 0)
        assert id_of(root, DESI, "knot") == id_of(root, DESI, "second") == 0


class TestRegionOrder:
    """The order of the regions of a pass does not change what links."""

    def test_a_claim_beats_a_link_of_an_earlier_region(self, root, ingest):
        first, later = regions()
        lvdb = rows([{"id": "a", "place": first, "links": [link(PGC, 5)]}])
        hecate = rows(
            [
                {"id": 1, "place": first, "links": [link(PGC, 5)]},
                {"id": 2, "place": later, "claims": [claim(*PGC, 5)]},
            ]
        )
        result = ingest([(LVDB, lvdb), (HECATE, hecate)])
        a = id_of(root, LVDB, "a")
        assert id_of(root, HECATE, 2) == a
        assert id_of(root, HECATE, 1) not in (0, a)
        assert counts(result, "hecate")["link_conflicts"] == 1

    def test_a_link_never_takes_an_object_that_a_claim_joins(self, root, ingest):
        first, later = regions()
        ingest([(HECATE, rows([{"id": 1, "place": later}]))])
        row = id_of(root, HECATE, 1)
        # Far from the row, so that only the claim joins them.
        away = offset(*first, 120, float(sky.position_angle(*later, *first)))
        lvdb = rows([{"id": "g", "place": away, "links": [link(PGC, 5)]}])
        # Row 1 joins g to its own object; row 2 links g.
        hecate = rows(
            [
                {"id": 1, "place": later, "claims": [claim("lvdb", "1", "g")]},
                {"id": 2, "place": away, "links": [link(PGC, 5)]},
            ]
        )
        result = ingest([(LVDB, lvdb), (HECATE, hecate)])
        assert id_of(root, LVDB, "g") == id_of(root, HECATE, 1) == row
        assert id_of(root, HECATE, 2) not in (0, row)
        assert counts(result, "hecate")["link_conflicts"] == 1

    def test_a_link_never_takes_an_object_that_an_earlier_pass_joins(
        self, root, ingest
    ):
        first, later = regions()
        ingest([(HECATE, rows([{"id": 1, "place": later}]))])
        row = id_of(root, HECATE, 1)
        away = offset(*first, 120, float(sky.position_angle(*later, *first)))
        lvdb = rows([{"id": "g", "place": away, "links": [link(PGC, 5)]}])
        both = [claim("lvdb", "1", "g"), claim("hecate", "1", 1)]
        lvg = rows([{"id": "h", "place": later, "claims": both}])
        # Row 2 links g, which LVG joins to row 1's object.
        hecate = rows(
            [
                {"id": 1, "place": later},
                {"id": 2, "place": first, "links": [link(PGC, 5)]},
            ]
        )
        result = ingest([(LVDB, lvdb), (LVG, lvg), (HECATE, hecate)])
        assert id_of(root, LVDB, "g") == row
        assert id_of(root, HECATE, 2) not in (0, row)
        assert counts(result, "hecate")["link_conflicts"] == 1

    def test_one_claimed_id_goes_to_one_object(self, root, ingest):
        first, later = regions()
        hecate = rows(
            [
                {"id": 1, "place": first, "claims": [claim(*PGC, 9)]},
                {"id": 2, "place": later, "claims": [claim(*PGC, 9)]},
            ]
        )
        ingest([(HECATE, hecate)])
        assert holders(root, PGC, 9) == {id_of(root, HECATE, 1)}

    def test_a_claimed_id_goes_before_a_linked_id(self, root, ingest):
        first, later = regions()
        hecate = rows(
            [
                {"id": 1, "place": first, "links": [link(SIMBAD_OID, 9)]},
                {"id": 2, "place": later, "claims": [claim(*SIMBAD_OID, 9)]},
            ]
        )
        ingest([(HECATE, hecate)])
        assert holders(root, SIMBAD_OID, 9) == {id_of(root, HECATE, 2)}

    def test_an_id_given_twice_by_one_row_is_no_conflict(self, root, ingest):
        given = [claim(*PGC, 9)]
        result = ingest([(HECATE, rows([{"id": 1, "claims": given, "links": given}]))])
        assert holders(root, PGC, 9) == {id_of(root, HECATE, 1)}
        assert result.entry["counts"]["conflicts"] == 0


class TestTwins:
    """A row's twin joins the ID that the twin's row held in a past ingest."""

    def test_the_twin_s_id_and_its_other_rows_join_the_row_s(self, root, ingest):
        ned = rows([{"id": "A", "z": Z}, {"id": "B", "arcsec": 3, "z": Z}])
        desi = rows([{"id": "t", "arcsec": 3, "z": Z}])
        ingest([(NED, ned), (DESI, desi)])
        first, second = id_of(root, NED, "A"), id_of(root, NED, "B")
        assert id_of(root, DESI, "t") == second != first
        ned = rows([{"id": "A", "z": Z, "twins": ["B"]}])
        result = ingest([(NED, ned), (DESI, desi)])
        assert id_of(root, NED, "A") == id_of(root, DESI, "t") == first
        assert id_of(root, NED, "B") == first
        assert result.entry["counts"]["merged"] == 1
        assert result.entry["counts"]["conflicts"] == 0

    def test_a_row_with_no_id_takes_its_twin_s(self, root, ingest):
        ingest([(NED, rows([{"id": "B", "arcsec": 3, "z": Z}]))])
        second = id_of(root, NED, "B")
        result = ingest([(NED, rows([{"id": "A", "z": Z, "twins": ["B"]}]))])
        assert id_of(root, NED, "A") == second
        assert result.entry["counts"]["minted"] == 0

    def test_a_twin_that_no_id_holds_does_nothing(self, root, ingest):
        result = ingest([(NED, rows([{"id": "A", "z": Z, "twins": ["B"]}]))])
        assert id_of(root, NED, "A") != 0
        assert id_of(root, NED, "B") == 0
        assert result.entry["counts"]["minted"] == 1

    def test_an_object_with_another_id_of_the_catalogue_stays(self, root, ingest):
        claims = [claim("ned", "1", "B"), claim("ned", "1", "C")]
        ingest([(HECATE, rows([{"id": "h", "arcsec": 3, "z": Z, "claims": claims}]))])
        held = id_of(root, HECATE, "h")
        assert id_of(root, NED, "B") == id_of(root, NED, "C") == held
        result = ingest(
            [
                (HECATE, rows([{"id": "h", "arcsec": 3, "z": Z}])),
                (NED, rows([{"id": "A", "z": Z, "twins": ["B"]}])),
            ]
        )
        assert id_of(root, NED, "A") not in (0, held)
        assert "also holds ned/1/C; not joined" in result.report

    def test_two_twins_on_one_object_join_it_once(self, root, ingest):
        claims = [claim("ned", "1", "B"), claim("ned", "1", "C")]
        ingest(
            [
                (HECATE, rows([{"id": "h", "arcsec": 3, "z": Z, "claims": claims}])),
                (NED, rows([{"id": "A", "arcsec": 30, "z": Z}])),
            ]
        )
        assert id_of(root, NED, "A") not in (0, id_of(root, HECATE, "h"))
        result = ingest(
            [
                (HECATE, rows([{"id": "h", "arcsec": 3, "z": Z}])),
                (NED, rows([{"id": "A", "arcsec": 30, "z": Z, "twins": ["B", "C"]}])),
            ]
        )
        assert id_of(root, NED, "A") == id_of(root, HECATE, "h")
        assert result.entry["counts"]["merged"] == 1
        assert result.entry["counts"]["conflicts"] == 0

    def test_two_simbad_objects_stay_apart(self, root, ingest):
        ned = rows(
            [
                {"id": "A", "z": Z, "links": [link(SIMBAD_OID, 9)]},
                {"id": "B", "arcsec": 3, "z": Z, "links": [link(SIMBAD_OID, 8)]},
            ]
        )
        desi = rows([{"id": "t", "arcsec": 3, "z": Z}])
        ingest([(NED, ned), (DESI, desi)])
        first, second = id_of(root, NED, "A"), id_of(root, NED, "B")
        ned = rows(
            [{"id": "A", "z": Z, "links": [link(SIMBAD_OID, 9)], "twins": ["B"]}]
        )
        result = ingest([(NED, ned), (DESI, desi)])
        assert id_of(root, NED, "A") == first
        assert id_of(root, DESI, "t") == second
        assert result.entry["counts"]["merged"] == 0
        assert "not joined" in result.report

    def test_two_spectra_of_a_survey_stay_apart(self, root, ingest):
        ned = rows([{"id": "A", "z": Z}, {"id": "B", "arcsec": 3, "z": Z}])
        desi = rows([{"id": "s", "z": Z}, {"id": "t", "arcsec": 3, "z": Z}])
        ingest([(NED, ned), (DESI, desi)])
        first, second = id_of(root, NED, "A"), id_of(root, NED, "B")
        assert first != second == id_of(root, DESI, "t")
        result = ingest(
            [(NED, rows([{"id": "A", "z": Z, "twins": ["B"]}])), (DESI, desi)]
        )
        assert id_of(root, NED, "A") == first
        assert id_of(root, DESI, "t") == second
        assert result.entry["counts"]["merged"] == 0
        assert "both objects hold [('desi', '1')], not joined" in result.report

    def test_two_rows_with_one_twin(self, root, ingest):
        ned = rows(
            [
                {"id": "A", "z": Z},
                {"id": "B", "arcsec": 3, "z": Z},
                {"id": "C", "arcsec": 6, "z": Z},
            ]
        )
        ingest([(NED, ned)])
        ned = rows(
            [
                {"id": "A", "z": Z, "twins": ["B"]},
                {"id": "C", "arcsec": 6, "z": Z, "twins": ["B"]},
            ]
        )
        result = ingest([(NED, ned)])
        assert id_of(root, NED, "A") != id_of(root, NED, "C")
        assert result.entry["counts"]["merged"] == 1
        assert "took in this pass" in result.report


class TestStarSystemsBeforeTheGalaxies:
    """The star systems run before the galaxy passes and reach a galaxy
    through its SIMBAD oid. Their resolver drops only the IDs of the tables
    of the passes before it, so the galaxy keeps its ID."""

    def test_a_galaxy_keeps_its_id(self, root, backup):
        galaxy = rows([{"id": 1, "links": [link(SIMBAD_OID, 999)]}])
        star = gaia_rows([{"id": 5, "ra": RA + 1.0, "dec": DEC, "mint": False}])

        def run_once(galaxy_id: int) -> None:
            """An ingest whose star systems find no row of `galaxy_id` yet."""
            with IngestRun.start(root, backup, (GALAXY,), META) as run:
                run.add(GAIA, [star])
                resolver = RunResolver(run, True)
                found = resolver.objects(np.array([galaxy_id], np.int64))
                assert found.tolist() == [0]
                run.add(HECATE, [galaxy])
                run.commit()

        run_once(0)
        first = id_of(root, HECATE, 1)
        assert first
        assert Registry(root).lookup(*SIMBAD_OID, ["999"]).tolist() == [first]
        run_once(first)
        assert id_of(root, HECATE, 1) == first


# A dwarf at 6 Mpc (z 0.013 at most) and a spectrum at z 0.3 0.3″ away.
DWARF = {"id": 1, "limit": 0.013, "rank": 1.0}
BEHIND = {"id": 7, "arcsec": 0.3, "z": 0.3}


class TestDistanceLimit:
    """A survey spectrum above the redshift that a galaxy's measured distance
    allows is another galaxy behind it, also when its id linked it to the
    galaxy before. A catalogue row names its galaxy, so it stays."""

    def test_a_spectrum_behind_mints(self, root, ingest):
        ingest([(LVG, rows([DWARF])), (SURVEY, rows([BEHIND]))])
        assert id_of(root, SURVEY, 7) not in (0, id_of(root, LVG, 1))

    def test_a_link_of_before_is_released(self, root, ingest):
        unlimited = {"id": 1}
        ingest([(LVG, rows([unlimited])), (SURVEY, rows([BEHIND]))])
        dwarf = id_of(root, LVG, 1)
        assert id_of(root, SURVEY, 7) == dwarf
        result = ingest([(LVG, rows([DWARF])), (SURVEY, rows([BEHIND]))])
        assert counts(result, "survey")["released_links"] == 1
        assert id_of(root, SURVEY, 7) not in (0, dwarf)
        assert id_of(root, LVG, 1) == dwarf

    def test_a_catalogue_row_stays(self, root, ingest):
        ingest([(LVG, rows([{"id": 1}])), (NED, rows([BEHIND]))])
        dwarf = id_of(root, LVG, 1)
        result = ingest([(LVG, rows([DWARF])), (NED, rows([BEHIND]))])
        assert counts(result, "ned").get("released_links", 0) == 0
        assert id_of(root, NED, 7) == dwarf

    def test_a_link_to_an_object_joined_to_the_dwarf_is_released(self, root, ingest):
        """The spectrum's id links the HECATE galaxy, which a claim of this
        run joins to the limited dwarf of LVG."""
        hecate = {"id": 1}
        ingest([(HECATE, rows([hecate])), (SURVEY, rows([BEHIND]))])
        galaxy = id_of(root, HECATE, 1)
        assert id_of(root, SURVEY, 7) == galaxy
        apart = DWARF | {"arcsec": 30.0, "at": 90.0}
        claimed = hecate | {"claims": [link(("lvg", "1"), 1)]}
        result = ingest(
            [
                (LVG, rows([apart])),
                (HECATE, rows([claimed])),
                (SURVEY, rows([BEHIND])),
            ]
        )
        assert id_of(root, LVG, 1) == id_of(root, HECATE, 1)
        assert counts(result, "survey")["released_links"] == 1
        assert id_of(root, SURVEY, 7) not in (0, id_of(root, HECATE, 1))

    @pytest.mark.parametrize(("ned_rank", "released"), [(1.05, False), (2.5, True)])
    def test_the_limit_of_the_best_ranked_distance_counts(
        self, root, ingest, ned_rank, released
    ):
        """LVG's SN Ia at 20 Mpc allows z 0.010, NED's TRGB at 30 Mpc z
        0.013. The merge bounds by the better-ranked one, so a spectrum at
        z 0.012 stays with the galaxy when the TRGB ranks first."""
        spectrum = {"id": 7, "arcsec": 0.3, "z": 0.012}
        ingest(
            [
                (LVG, rows([{"id": 1}])),
                (NED, rows([{"id": 1}])),
                (SURVEY, rows([spectrum])),
            ]
        )
        galaxy = id_of(root, LVG, 1)
        assert id_of(root, SURVEY, 7) == galaxy
        sn_ia = {"id": 1, "limit": 0.010, "rank": 2.1}
        trgb = {"id": 1, "limit": 0.013, "rank": ned_rank}
        result = ingest(
            [(LVG, rows([sn_ia])), (NED, rows([trgb])), (SURVEY, rows([spectrum]))]
        )
        assert counts(result, "survey").get("released_links", 0) == int(released)
        assert (id_of(root, SURVEY, 7) == galaxy) != released
