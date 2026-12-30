"""Tests for the X-ray binaries: the class of the compact object, the papers'
masses, the catalogue distance, the facts of the accretion disk, the pass
rows and the pairs of the points."""

import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pytest

from space_map_data.constants.stars import (
    compact_masses,
    xray_ephemerides,
    xray_papers,
)
from space_map_data.constants.stars.binaries import Value
from space_map_data.constants.stars.compact_masses import (
    BLACKCAT_CATALOGUE,
    LMXB_CATALOGUE,
    PAPERS_CATALOGUE,
    Distance,
    DistanceMethod,
    Inclination,
    Measurement,
    Method,
    says_black_hole,
)
from space_map_data.constants.stars.disk_axes import Axis, Kind
from space_map_data.constants.stars.xray_ephemerides import Ephemeris, Event, _lmxb
from space_map_data.download.cds import README
from space_map_data.export.extrasolar import disks
from space_map_data.extrasolar import stars
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.placement import (
    GEOMETRIC,
    placement,
    star_distance,
    with_distance_group,
    xray_distances,
)
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.sources import xray_binaries as xrb
from space_map_data.extrasolar.sources.gaia import GAIA_DR4
from space_map_data.extrasolar.sources.simbad import SimbadList, SimbadObject
from space_map_data.extrasolar.systems import assemble, catalogue, drawn, elements
from space_map_data.extrasolar.systems import ingest as systems_ingest
from space_map_data.extrasolar.systems import simbad as simbad_trees
from space_map_data.extrasolar.systems.build import build
from space_map_data.extrasolar.systems.distance import DISTANCES
from space_map_data.extrasolar.systems.ingest import held_names
from space_map_data.extrasolar.systems.msc import msc_nodes
from space_map_data.extrasolar.systems.pairs import PAIRS, orbit_pairs
from space_map_data.extrasolar.systems.prepare import Inputs
from space_map_data.extrasolar.tables import (
    FORTIN_HMXB,
    FORTIN_LMXB,
    METADATA,
    POINT_SOURCE,
    REDSHIFT,
    SYSTEM,
    SYSTEM_TABLE,
    X_RAY_BINARY,
    XRB_PAPERS,
)
from tests.extrasolar.systems_fakes import FakeResolver, fact, msc_comp, msc_pair
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz
from tests.extrasolar.test_systems_ingest import gaia_rows, source_id, table
from tests.extrasolar.test_ulx import LOST, M101, M101_ULX1, OTHER, idents


def fortin(**values) -> dict:
    """A row of Fortin's low-mass catalogue with no facts but its names."""
    row = dict.fromkeys(
        (
            "Popular_ID", "best_ID", "Compact", "Spin_period", "Spin_period_err",
            "Bursts", "Mx", "Mx_err", "Mx_flag", "Mx_ref", "Mo", "Period",
            "Period_err", "Eccentricity", "Spectype", "Class", "Gaia_flag",
            "Other_Distance", "Other_Distance_err", "Other_Distance_flag",
        )
    )  # fmt: skip # the columns side by side
    return row | {"Main_ID": "X", "Gaia_ID": 0, "RAdeg": 10.0, "DEdeg": 20.0} | values


def watchdog(cls: str, **values) -> dict:
    return {
        "names": ["W"],
        "class": cls,
        "ra": 0.0,
        "dec": 0.0,
        "variability": None,
        "year": None,
        "distance": None,
        "inclination": None,
        "luminosity": None,
        "outbursts": [],
    } | values


def blackcat(dynamical: bool | None, **values) -> dict:
    return {
        "names": ["B"],
        "dynamical": dynamical,
        "ra": 0.0,
        "dec": 0.0,
        "year": None,
        "distance": None,
        "peak_flux": None,
        "outburst": None,
        "quiescent": None,
        "reddening": None,
        "inclination": None,
    } | values


def first(source: str, row: dict, w=None, b=None, paper=None) -> xrb.Sourced | None:
    """The best distance of `xrb._distances`."""
    return next(iter(xrb._distances(source, row, w, b, paper)), None)


def best(source: str, row: dict, w=None, b=None, paper=None) -> tuple:
    """The best distance and its catalogue."""
    found = first(source, row, w, b, paper)
    return (None, None) if found is None else (found.distance, found.catalogue)


def judged(row: dict, w=None, b=None, papers=()) -> tuple[str, str | None]:
    found = xrb.compact_object(FORTIN_LMXB, row, w, b, papers)
    return found.kind, found.status


class TestPaperRule:
    """A paper's mass confirms a black hole over 3 M☉ and disagrees under."""

    def test_a_mass(self):
        assert says_black_hole(Measurement("p", mass=Value(5.0, 1.0))) is True
        assert says_black_hole(Measurement("p", mass=Value(2.7, 0.7, 0.5))) is False

    def test_a_lower_limit_under_3_tells_nothing(self):
        """A mass function of 2.73 M☉ is no mass under 3 M☉."""
        assert says_black_hole(Measurement("p", low=2.73)) is None
        assert says_black_hole(Measurement("p", low=3.17)) is True

    def test_a_range_that_reaches_under_3_disagrees(self):
        assert says_black_hole(Measurement("p", low=2.3, high=9.5)) is False

    def test_a_line_width_mass_does_not_confirm(self):
        item = Measurement("p", Method.LINE_WIDTH, mass=Value(6.4, 3.2, 2.0))
        assert says_black_hole(item) is None

    def test_a_star_disagrees(self):
        assert says_black_hole(Measurement("p", compact=False)) is False

    def test_every_reference_is_listed(self):
        cited = {m.reference for ms in compact_masses.MEASUREMENTS.values() for m in ms}
        assert cited <= set(compact_masses.REFERENCES)


class TestCompactObject:
    """The class and status of the compact object, from every source."""

    def test_a_catalogue_black_hole_is_a_candidate(self):
        assert judged(fortin(Compact="BH")) == ("black hole", "candidate")

    def test_watchdog_class_a_confirms(self):
        assert judged(fortin(), watchdog("A")) == ("black hole", "confirmed")

    def test_blackcat_dynamical_confirms(self):
        assert judged(fortin(), b=blackcat(True)) == ("black hole", "confirmed")
        assert judged(fortin(), b=blackcat(False)) == ("black hole", "candidate")

    def test_a_paper_confirms_and_is_the_reference(self):
        papers = (Measurement("p", mass=Value(9.0, 1.0)),)
        found = xrb.compact_object(FORTIN_LMXB, fortin(), None, None, papers)
        assert (found.kind, found.status, found.reference) == (
            "black hole",
            "confirmed",
            "p",
        )

    def test_a_disagreeing_paper_makes_a_candidate(self):
        """GRO J0422+32: WATCHDOG class A, and a paper's 2.7 M☉."""
        papers = (Measurement("p", mass=Value(2.7, 0.7, 0.5)),)
        found = judged(fortin(Compact="BH"), watchdog("A"), papers=papers)
        assert found == ("black hole", "candidate")

    def test_pulsations_make_a_candidate_of_a_confirmed_one(self):
        assert judged(fortin(Spin_period=1.2), watchdog("A")) == (
            "black hole",
            "candidate",
        )

    def test_fortins_confirmed_status_is_not_a_confirmation(self):
        row = fortin(Compact="BH", Status="confirmed")
        assert judged(row) == ("black hole", "candidate")

    def test_a_neutron_star_pulses_or_bursts(self):
        assert judged(fortin(Compact="NS", Spin_period=0.7)) == ("neutron star", None)
        assert judged(fortin(Bursts="yes")) == ("neutron star", None)

    def test_a_catalogue_neutron_star_alone_is_a_compact_object(self):
        assert judged(fortin(Compact="NS")) == ("compact object", None)
        assert judged(fortin(Compact="BH / WD")) == ("compact object", None)
        assert judged(fortin()) == ("compact object", None)

    def test_a_companion_the_newest_paper_shows_to_be_a_star(self):
        """MWC 656: no black hole, whatever the catalogues say."""
        papers = (
            Measurement("a", low=3.8, high=6.9),
            Measurement("b", compact=False),
        )
        found = xrb.compact_object(
            FORTIN_HMXB, fortin(Compact="BH"), watchdog("A"), None, papers
        )
        assert (found.kind, found.status, found.reference) == ("star", None, "b")

    def test_a_star_that_a_newer_paper_overturns_leaves_a_candidate(self):
        papers = (
            Measurement("a", compact=False),
            Measurement("b", low=3.8, high=6.9),
        )
        assert judged(fortin(Compact="BH"), papers=papers) == (
            "black hole",
            "candidate",
        )


class TestCatalogueValues:
    """The catalogue distance, the compact mass and the joins."""

    def test_the_preferred_catalogue_wins_over_a_smaller_error(self):
        row = fortin(Other_Distance=8.0, Other_Distance_err=2.0, Other_Distance_flag=0)
        precise = watchdog("A", distance=xrb.Quoted(2.0, 0.2, 0.2))
        found, catalogue = best(FORTIN_LMXB, row, precise, None)
        assert catalogue == FORTIN_LMXB
        assert found is not None and found.method is None
        assert found.columns == pytest.approx((8000.0, 6000.0, 10000.0))
        newest = blackcat(False, distance=xrb.Quoted(5.0, 2.5, 2.5))
        found, catalogue = best(FORTIN_LMXB, row, precise, newest)
        assert catalogue == "blackcat"

    def test_an_assumed_distance_is_left_out(self):
        row = fortin(Other_Distance=8.0, Other_Distance_err=2.0, Other_Distance_flag=2)
        assert best(FORTIN_LMXB, row, None, None) == (None, None)

    @pytest.mark.parametrize("error", [-1.0, -99.0, 0.0, None])
    def test_a_distance_with_no_error_is_an_estimate_with_no_bounds(self, error):
        """Fortin's -1 and -99, and the high-mass catalogue's 0, are no
        error. A measure comes first, however wide."""
        row = fortin(
            Other_Distance=8.0, Other_Distance_err=error, Other_Distance_flag=0
        )
        found, catalogue = best(FORTIN_LMXB, row, None, None)
        assert (found, catalogue) == (
            xrb.Quoted(8.0, None, None, xrb.ESTIMATE),
            FORTIN_LMXB,
        )
        assert found is not None and found.columns == (8000.0, None, None)
        found, catalogue = best(
            FORTIN_LMXB, row, watchdog("A", distance=xrb.Quoted(2.0, 1.5, 1.5)), None
        )
        assert catalogue == "watchdog"
        assert found is not None
        assert found.columns == pytest.approx((2000.0, 500.0, 3500.0))

    def test_an_approximate_value_comes_after_a_measure(self):
        approximate = blackcat(False, distance=xrb._quoted(6.0, 0.1, 0.1, True))
        measured = watchdog("A", distance=xrb.Quoted(3.0, 2.0, 2.0))
        found, catalogue = best(FORTIN_LMXB, fortin(), measured, approximate)
        assert catalogue == "watchdog"
        found, catalogue = best(FORTIN_LMXB, fortin(), None, approximate)
        assert catalogue == "blackcat"
        assert found == xrb.Quoted(6.0, 0.1, 0.1, xrb.ESTIMATE)

    @pytest.mark.parametrize("name", ["Gaia_Distance", "Distance"])
    def test_fortins_gaia_distance_comes_last(self, name):
        """The low-mass catalogue's `Gaia_Distance` and the high-mass one's
        `Distance` are in pc, the lower error negative. They count only for a
        row that names its Gaia star."""
        values = {name: 3401.0, f"{name}_err_lo": -171.0, f"{name}_err_up": 186.0}
        found, catalogue = best(FORTIN_HMXB, fortin(Gaia_ID=5, **values), None, None)
        assert catalogue == FORTIN_HMXB
        assert found is not None and found.method == GEOMETRIC
        assert found.columns == pytest.approx((3401.0, 3230.0, 3587.0))
        estimate = watchdog("A", distance=xrb._quoted(8.0, None, None))
        _, catalogue = best(FORTIN_HMXB, fortin(Gaia_ID=5, **values), estimate, None)
        assert catalogue == "watchdog"
        assert best(FORTIN_HMXB, fortin(**values), None, None) == (None, None)

    def test_a_papers_distance_replaces_the_catalogues(self):
        """It keeps its method and names its paper. A radio parallax is
        `parallax`."""
        row = fortin(Other_Distance=8.0, Other_Distance_err=0.1)
        paper = Distance("p", Value(2.0, 0.3, 0.2), DistanceMethod.RADIO_PARALLAX)
        found = first(FORTIN_LMXB, row, None, None, paper)
        assert found == xrb.Sourced(
            xrb.Quoted(2.0, 0.2, 0.3, "parallax"), "literature", "p"
        )
        found = first(FORTIN_LMXB, row, None, None, Distance("q", Value(3.0)))
        assert found is not None and found.distance.method == "independent"
        assert found.distance.columns == (3000.0, None, None)

    def test_fortins_reference_and_its_cluster_distance(self):
        """Fortin's other distance names its paper. One from a catalogue of
        clusters is `cluster` and comes before a measure."""
        row = fortin(
            Other_Distance=4.521, Other_Distance_err=0.031, Other_Distance_ref="R"
        )
        found = first(FORTIN_LMXB, row, None, None, None)
        assert found is not None and (found.distance.method, found.reference) == (
            None,
            "R",
        )
        row["Other_Distance_ref"] = "2021MNRAS.505.5957B"
        newest = blackcat(False, distance=xrb.Quoted(5.0, 0.1, 0.1))
        found = next(iter(xrb._distances(FORTIN_LMXB, row, None, newest, None, True)))
        assert found.distance.method == "cluster"
        assert found.catalogue == FORTIN_LMXB

    def test_a_cluster_with_no_mean_parallax_gives_a_measure(self):
        """The point's parallax cannot test the membership, so the cluster's
        distance does not outrank it."""
        row = fortin(
            Other_Distance=2.809,
            Other_Distance_err=0.003,
            Other_Distance_ref="2020A&A...633A..99C",
        )
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[], parallaxes={}
        ).rows
        assert (found.distance_method, found.cluster_parallax) == (None, None)

    def test_another_stars_distance_is_left_out(self, monkeypatch):
        key = (*BLACKCAT_CATALOGUE, "B")
        monkeypatch.setitem(compact_masses.OTHER_STARS, key, "p")
        row = fortin(Other_Distance=6.0)
        near = blackcat(False, distance=xrb.Quoted(0.73, 0.03, 0.03))
        found, catalogue = best(FORTIN_LMXB, row, None, near)
        assert (found, catalogue) == (xrb._quoted(6.0, None, None), FORTIN_LMXB)

    def test_another_stars_counterpart_is_left_out(self, monkeypatch):
        """The binary is no point of the star, and keeps the cluster's
        distance and the cluster's parallax, but not the star's distance."""
        monkeypatch.setitem(
            compact_masses.OTHER_COUNTERPARTS, (*LMXB_CATALOGUE, "X"), "p"
        )
        row = fortin(
            Gaia_ID=5,
            Gaia_flag=2,
            Gaia_Distance=1600.0,
            Other_Distance=8.0,
            Other_Distance_err=0.1,
            Other_Distance_ref="2021MNRAS.505.5957B",
            Globular_cluster="NGC  1",
        )
        (found,) = xrb.read_xray_binaries(
            papers=[],
            lmxb=[row],
            hmxb=[],
            watchdog=[],
            blackcat=[],
            parallaxes={"ngc 1": (0.13, 0.01)},
        ).rows
        assert (found.gaia, found.facts["gaia_association"]) == (0, None)
        assert found.distance is not None
        assert (found.distance_method, found.distance[0]) == ("cluster", 8000.0)
        assert found.cluster_parallax == (0.13, 0.01)
        assert found.field_distance is None
        assert found.other_star == 5

    def test_another_stars_simbad_object_is_left_out(self, monkeypatch):
        """47 Tuc W17: the SIMBAD object of the star that the paper excludes
        is 0.62″ away. It is no point of the binary."""
        monkeypatch.setitem(
            compact_masses.OTHER_COUNTERPARTS, (*LMXB_CATALOGUE, "X"), "p"
        )
        found = xrb.read_xray_binaries(
            papers=[], lmxb=[fortin(Gaia_ID=5)], hmxb=[], watchdog=[], blackcat=[]
        )
        dec = 20.0 + 0.62 / 3600
        positions = {"7": (10.0, dec)}
        for gaia, oid in (("5", 0), ("6", 7)):
            stars = simbad_list((7, "Star", 10.0, dec, gaia))
            (item,) = xrb.simbad_counterparts(
                found, stars, positions, unpositioned
            ).rows
            assert item.simbad == oid

    def test_the_online_cells(self):
        """Lines and slashes part alternatives. A "~" makes an estimate. A
        limit, a wide range, a range with no positive middle or a text is
        none."""
        cases = {
            ("3.46+2.18-1.03/ 2.96±0.33",): xrb.Quoted(2.96, 0.33, 0.33),
            ("7.5+1.8-1.4",): xrb.Quoted(7.5, 1.4, 1.8),
            ("6", "0.73±0.03"): xrb.Quoted(0.73, 0.03, 0.03),
            (">3 / 2.2+0.5-0.6",): xrb.Quoted(2.2, 0.6, 0.5),
            ("∼10.5",): xrb.Quoted(10.5, None, None, xrb.ESTIMATE),
            ("~2.2±0.2",): xrb.Quoted(2.2, 0.2, 0.2, xrb.ESTIMATE),
            ("∼7.5+1.8-1.4",): xrb.Quoted(7.5, 1.4, 1.8, xrb.ESTIMATE),
            ("0-0",): None,
            ("≥6 / >2.29",): None,
            ("4.7-11.5",): None,
            ("4.0-5.0",): xrb.Quoted(4.5, 0.5, 0.5, xrb.ESTIMATE),
            ("1 pc of Sgr A*",): None,
            ("",): None,
        }
        for cell, expected in cases.items():
            assert xrb._online_distance(list(cell)) == expected, cell

    @pytest.mark.parametrize(
        ("low", "high", "placed"), [(3.0, 3.9, True), (2.8, 4.3, False)]
    )
    def test_a_range_places_at_its_middle_when_narrow(self, low, high, placed):
        """(max − min)/middle ≤ 30%, as for a pulsar's bounds: an estimate
        whose ends are its bounds."""
        found = xrb._range(low, high)
        if not placed:
            assert found is None
            return
        assert found is not None and found.method == xrb.ESTIMATE
        assert found.columns == pytest.approx((3450.0, 3000.0, 3900.0))

    @pytest.mark.parametrize("error", [-1.0, -99.0])
    def test_a_mass_and_a_period_with_no_error(self, error):
        row = fortin(Mx=5.0, Mx_err=error, Period=0.3, Period_err=error)
        mass = xrb._compact_mass(FORTIN_LMXB, row, ())
        assert (mass["compact_mass_lower"], mass["compact_mass_upper"]) == (
            None,
            None,
        )
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        ).rows
        assert found.facts["orbital_period_error"] is None

    def test_a_later_star_leaves_no_older_mass(self):
        """HD 96670: eclipses show a stripped star, whose range is the
        mass, not the older paper's black hole."""
        papers = (
            Measurement("old", mass=Value(6.2, 0.9, 0.7)),
            Measurement("new", low=4.5, high=4.8, compact=False),
        )
        found = xrb._compact_mass(FORTIN_HMXB, fortin(Mx=6.2), papers)
        assert (found["compact_mass_lower"], found["compact_mass_upper"]) == (4.5, 4.8)
        assert found["compact_mass_reference"] == "new"
        unweighed = (papers[0], Measurement("new", compact=False))
        assert xrb._compact_mass(FORTIN_HMXB, fortin(Mx=6.2), unweighed) == {}

    def test_the_stripped_stars_of_the_papers(self):
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[],
            hmxb=[
                fortin(Main_ID="MWC 656", Compact="BH"),
                fortin(Main_ID="HD 96670", Compact="BH", RAdeg=166.8, DEdeg=-59.9),
            ],
            watchdog=[],
            blackcat=[],
        )
        mwc, hd = (item.facts for item in found.rows)
        assert mwc["compact_mass"] == 1.48
        assert mwc["compact_mass_reference"] == "muller_horn_2026"
        assert "compact_mass" not in hd
        assert hd["compact_mass_reference"] == "naze_2025"

    def test_the_latest_paper_gives_the_mass(self):
        papers = (
            Measurement("old", mass=Value(3.97, 0.95)),
            Measurement("new", mass=Value(2.7, 0.7, 0.5)),
        )
        found = xrb._compact_mass(FORTIN_LMXB, fortin(Mx=5.0, Mx_err=1.0), papers)
        assert found["compact_mass_reference"] == "new"
        assert found["compact_mass_lower"] == pytest.approx(2.2)
        assert found["compact_mass_upper"] == pytest.approx(3.4)

    def test_fortins_mass_unless_assumed(self):
        row = fortin(Mx=5.0, Mx_err=1.0, Mx_ref="2014ApJ")
        assert xrb._compact_mass(FORTIN_LMXB, row, ())["compact_mass"] == 5.0
        assert xrb._compact_mass(FORTIN_LMXB, row | {"Mx_flag": 2}, ()) == {}

    def test_a_name_joins_before_a_position(self):
        rows = [
            fortin(Main_ID="V* V518 Per", Popular_ID="GRO J0422+32"),
            fortin(Main_ID="Other", RAdeg=1.0, DEdeg=1.0),
        ]
        named = watchdog("A", names=["GRO J0422+32"], ra=1.0, dec=1.0)
        near = watchdog("B", names=["Elsewhere"], ra=1.001, dec=1.0)
        found = xrb._join(rows, [named, near], "watchdog", Counter())
        assert found[0] is named and found[1] is near

    def test_too_far_joins_nothing(self):
        far = watchdog("B", names=["Elsewhere"], ra=11.0, dec=20.0)
        assert xrb._join([fortin()], [far], "watchdog", Counter()) == {}

    def test_a_second_object_that_names_a_taken_row_tries_its_position(self):
        rows = [
            fortin(Main_ID="A", RAdeg=1.0, DEdeg=1.0),
            fortin(Main_ID="B", RAdeg=5.0, DEdeg=5.0),
        ]
        first = watchdog("A", names=["A"], ra=1.0, dec=1.0)
        second = watchdog("B", names=["A"], ra=5.0, dec=5.001)
        counts: Counter = Counter()
        found = xrb._join(rows, [first, second], "watchdog", counts)
        assert found[0] is first and found[1] is second
        assert counts["watchdog: objects that name a binary that another took"] == 1

    def test_a_precise_fortin_position_joins_only_near_it(self):
        """MAXI J1744-294 is 19″ from a Fortin binary whose Chandra position is
        good to 0.06″; a coarse Fortin position reaches 3σ."""
        object_ = watchdog("B", names=["Elsewhere"], ra=10.005, dec=20.0)
        precise = fortin(PosErr=0.06 / 3600)
        coarse = fortin(PosErr=7.0 / 3600)
        assert xrb._join([precise], [object_], "watchdog", Counter()) == {}
        assert xrb._join([coarse], [object_], "watchdog", Counter()) == {0: object_}

    def test_the_names(self):
        assert xrb._name(FORTIN_LMXB, fortin(Popular_ID="GRO J0422+32")) == (
            "GRO J0422+32"
        )
        assert xrb._name(FORTIN_HMXB, fortin(Main_ID="Cyg X-1")) == "Cyg X-1"
        assert xrb._name(FORTIN_HMXB, fortin(Main_ID="gam Cas")) == (
            "Gamma Cassiopeiae"
        )


# The binary of `binaries` whose point holds its pair.
HELD = frozenset({"V* V518 Per"})


def binaries() -> xrb.XrayBinaries:
    """A resolved binary that Gaia sees, an unresolved one, and one that
    Gaia does not see."""
    rows = [
        fortin(
            Main_ID="V* V518 Per",
            Popular_ID="GRO J0422+32",
            Compact="BH",
            Gaia_ID=172650748928103552,
            Mo=0.5,
            Period=5.0904,
        ),
        fortin(Main_ID="4U 1700+24", Gaia_ID=7),
        fortin(Main_ID="MAXI J1305-704", Compact="BH"),
    ]
    return xrb.read_xray_binaries(
        papers=[], lmxb=rows, hmxb=[], watchdog=[], blackcat=[]
    )


class TestRows:
    """The pass rows claim the Gaia counterpart, else the binary's system;
    the resolved binaries are pairs of a point or of a root."""

    def test_the_rows(self):
        found = binaries()
        rows = xrb.engine_rows(found, FORTIN_LMXB, HELD).to_pylist()
        assert [r["catalogue_id"] for r in rows] == [
            "V* V518 Per",
            "4U 1700+24",
            "MAXI J1305-704",
        ]
        assert [r["claims"] for r in rows] == [
            [
                {
                    "catalogue": "gaia",
                    "release": "dr3",
                    "catalogue_id": "172650748928103552",
                }
            ],
            [{"catalogue": "gaia", "release": "dr3", "catalogue_id": "7"}],
            [
                {
                    "catalogue": "star-system",
                    "release": "fortin-lmxb",
                    "catalogue_id": "MAXI J1305-704",
                }
            ],
        ]
        assert [r["class"] for r in rows] == [None, "X-ray binary", "X-ray binary"]
        assert rows[0]["compact_type"] == "black hole"
        assert {r["mint"] for r in rows} == {False}
        assert found.counts[f"{FORTIN_LMXB}: with no Gaia DR3 id"] == 1

    def test_a_binary_that_gaia_does_not_see_has_no_point_distance(self):
        row = fortin(
            Main_ID="MAXI J1305-704",
            Other_Distance=7.5,
            Other_Distance_err=1.5,
            Other_Distance_flag=0,
        )
        found = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        )
        (out,) = xrb.engine_rows(found, FORTIN_LMXB, frozenset()).to_pylist()
        assert out["distance"] is None
        assert out["distance_catalogue"] == FORTIN_LMXB

    def test_the_pairs(self):
        pairs, held = xrb.system_pairs(binaries())
        assert pairs.schema == PAIRS
        assert pairs["system"].to_pylist() == ["V* V518 Per"]
        assert pairs["gaia1"].to_pylist() == [172650748928103552]
        assert pairs["known"].to_pylist() == ["x-ray"]
        assert held["V* V518 Per"].name == "GRO J0422+32"
        assert set(held) == {"V* V518 Per", "4U 1700+24", "MAXI J1305-704"}

    def test_a_resolved_point_that_holds_no_pair_of_its_own(self):
        """The drawer could not put the pair on the point: it stays an X-ray
        binary, not a plain star."""
        rows = xrb.engine_rows(binaries(), FORTIN_LMXB, frozenset()).to_pylist()
        assert rows[0]["class"] == "X-ray binary"

    def test_a_point_whose_companion_is_a_star_keeps_its_class(self):
        """HD 96670: no compact object, so not an X-ray binary either; its
        root, where no point is it, still is one."""
        rows = [
            fortin(Main_ID="HD 96670", Compact="BH", Gaia_ID=5),
            fortin(Main_ID="HD 96670", Compact="BH", RAdeg=166.8, DEdeg=-59.9),
        ]
        out = [
            xrb.engine_rows(
                xrb.read_xray_binaries(
                    papers=[], lmxb=[], hmxb=[row], watchdog=[], blackcat=[]
                ),
                FORTIN_HMXB,
                frozenset(),
            ).to_pylist()[0]
            for row in rows
        ]
        assert [r["compact_type"] for r in out] == ["star", "star"]
        assert [r["class"] for r in out] == [None, "X-ray binary"]

    def test_a_binary_in_both_catalogues_is_read_once(self):
        both = fortin(Main_ID="V* V4641 Sgr", Gaia_ID=9)
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[both],
            hmxb=[both | {"Main_ID": "SAX J1819.3-2525"}],
            watchdog=[],
            blackcat=[],
        )
        assert [r.source for r in found.rows] == [FORTIN_LMXB]

    def test_a_shared_name_or_position_is_the_same_binary(self):
        """XTE J1743-363 is the low-mass SWIFT J1743.1-3620: by its name, and
        by its position. A name 83″ away is a neighbour's (MAXI J1631-479)."""
        low = [
            fortin(
                Main_ID="SWIFT J1743.1-3620",
                Popular_ID="XTE J1743-363",
                RAdeg=265.7555,
                DEdeg=-36.3728,
            ),
            fortin(
                Main_ID="MAXI J1631-479",
                best_ID="AX J1631.9-4752",
                RAdeg=247.975,
                DEdeg=-47.8667,
            ),
        ]
        high = [
            fortin(Main_ID="XTE J1743-363", RAdeg=265.7555, DEdeg=-36.3728),
            fortin(Main_ID="XTE J1743-363", RAdeg=None, DEdeg=None),
            fortin(Main_ID="Elsewhere", RAdeg=265.7555, DEdeg=-36.37),
            fortin(Main_ID="AX J1631.9-4752", RAdeg=248.0083, DEdeg=-47.8747),
        ]
        found = xrb.read_xray_binaries(
            papers=[], lmxb=low, hmxb=high, watchdog=[], blackcat=[]
        )
        assert [r.main_id for r in found.rows if r.source == FORTIN_HMXB] == [
            "AX J1631.9-4752"
        ]
        assert (
            found.counts["high-mass binaries also in the low-mass catalogue, left out"]
            == 3
        )


class TestDesignation:
    """A Fortin row lies at the position of its Main_ID's arcsecond J2000
    designation when its own position is far from it: Fortin puts
    2CXO J174445.4-295045 at 1E 1740.7-2942, 12′ away."""

    MISPLACED = fortin(
        Main_ID="2CXO J174445.4-295045",
        Popular_ID="XMMU J174445.5-295044",
        best_ID="4XMM J174354.8-294443",
        Compact="NS",
        Gaia_ID=5,
        Gaia_flag=1,
        PosErr=6e-5,
        RAdeg=265.978478,
        DEdeg=-29.745278,
    )
    HIGH = fortin(
        Main_ID="1E 1740.7-2942",
        best_ID="4XMM J174354.8-294443",
        Compact="BH",
        RAdeg=265.978478,
        DEdeg=-29.745278,
    )

    def test_the_designations(self):
        assert xrb._designated("2CXO J174445.4-295045") == pytest.approx(
            (15 * (17 + 44 / 60 + 45.4 / 3600), -(29 + 50 / 60 + 45 / 3600))
        )
        assert xrb._designated("2MASS J17325067-2730015") == pytest.approx(
            (15 * (17 + 32 / 60 + 50.67 / 3600), -(27 + 30 / 60 + 1.5 / 3600))
        )
        for coarse in ("IGR J17407-2808", "MAXI J1810-222", "1E 1740.7-2942"):
            assert xrb._designated(coarse) is None

    def test_a_row_far_from_its_designation_moves_there(self):
        counts: Counter = Counter()
        row = xrb._placed(self.MISPLACED, counts)
        assert (row["RAdeg"], row["DEdeg"]) == xrb._designated(row["Main_ID"])
        assert (row["PosErr"], row["Gaia_ID"], row["Gaia_flag"], row["best_ID"]) == (
            None,
            0,
            None,
            None,
        )
        assert counts["rows at the position of their Main_ID, not their own"] == 1
        near = fortin(Main_ID="SWIFT J174540.7-290015", RAdeg=266.42, DEdeg=-29.0)
        assert xrb._placed(near, counts) is near

    def test_the_binary_at_its_position_keeps_its_row_and_black_hole(self):
        black_hole = watchdog("B", names=["1E 1740.7-2942"], ra=265.9785, dec=-29.7453)
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[self.MISPLACED],
            hmxb=[self.HIGH],
            watchdog=[black_hole],
            blackcat=[],
        )
        low, high = found.rows
        assert (low.name, low.gaia) == ("XMMU J174445.5-295044", 0)
        assert low.compact.kind != "black hole"
        assert (high.name, high.compact.kind) == ("1E 1740.7-2942", "black hole")
        assert "watchdog" in {item["source"] for item in high.compact.evidence}


class TestLoneBlackHoles:
    """A black hole of WATCHDOG or BlackCAT that joins no Fortin row is a
    binary of its own catalogue. One in a Magellanic Cloud is at the Cloud's
    distance, under the Cloud's galaxy."""

    @staticmethod
    def found(*objects) -> xrb.XrayBinaries:
        """The binaries after `simbad_counterparts` with the SIMBAD `objects`,
        each a Gaia star with a 5σ DR4 parallax."""
        found = xrb.read_xray_binaries(papers=[],
            lmxb=[fortin()],
            hmxb=[],
            watchdog=[
                watchdog("C", names=["IGR J18175-1530", "XTE J1817-155"], ra=274.39),
                watchdog(
                    "A", names=["4U 0538-641", "LMC X-3"], ra=84.73, dec=-64.08,
                    distance=xrb.Quoted(48.1, 2.2, 2.2),
                ),
            ],
            blackcat=[
                blackcat(False, names=["XTE J1817-155"], ra=274.4, dec=-15.5),
                blackcat(False, names=["Cen X-2"], ra=210.12, dec=-64.79, year=1966),
            ],
        )  # fmt: skip # one object per line
        positions = {str(oid): (ra, dec) for oid, _, ra, dec, _ in objects}
        return xrb.simbad_counterparts(
            found, simbad_list(*objects), positions, lambda ids: np.ones(len(ids), bool)
        )

    def test_each_has_a_row(self):
        found = self.found()
        rows = [item for item in found.rows if item.source != FORTIN_LMXB]
        assert [(r.source, r.main_id, r.cloud) for r in rows] == [
            ("watchdog", "IGR J18175-1530", None),
            ("watchdog", "4U 0538-641", "LMC"),
            ("blackcat", "Cen X-2", None),
        ]
        assert [r.compact.kind for r in rows] == ["black hole"] * 3
        assert rows[0].facts["kind"] is None
        assert rows[0].facts["variability"] == "transient"
        assert rows[2].facts["discovery_year"] == 1966
        assert not rows[0].point
        assert rows[0].claim == ("star-system", "watchdog", "IGR J18175-1530")
        assert found.counts["watchdog: black holes in the LMC"] == 1
        assert found.counts["blackcat: black holes on no Fortin binary"] == 1

    def test_a_5_sigma_parallax_is_galactic(self):
        """The Gaia star of a binary in the LMC's field has a 5σ parallax."""
        found = self.found((5, "X LMC X-3", 84.73, -64.08, "123"))
        (item,) = [item for item in found.rows if item.main_id == "4U 0538-641"]
        assert (item.simbad, item.cloud, item.distance_method) == (5, None, None)
        assert item.facts["distance_catalogue"] == "watchdog"
        assert xrb.galaxy_parents(found) == []

    def test_one_in_a_cloud(self):
        (lmc_x3,) = [item for item in self.found().rows if item.cloud]
        # WATCHDOG gives an older LMC distance, which the Cloud's replaces.
        assert lmc_x3.distance == (49000.0, 48500.0, 49500.0)
        assert lmc_x3.distance_method == "surface"
        assert lmc_x3.facts["distance_catalogue"] == "magellanic-clouds"
        # Orosz et al. 2014's dynamical mass.
        assert (lmc_x3.compact.status, lmc_x3.compact_mass) == ("confirmed", 6.98)
        assert lmc_x3.facts["inclination"] == 69.24
        (parents,) = xrb.galaxy_parents(self.found())
        assert parents.links.to_pylist() == [
            {
                "child": {
                    "catalogue": "watchdog",
                    "release": "2016",
                    "catalogue_id": "4U 0538-641",
                },
                "parent": {
                    "catalogue": "lvdb",
                    "release": "key",
                    "catalogue_id": "lmc",
                },
            }
        ]

    def test_a_distance_nearer_than_the_cloud_is_galactic(self):
        found = xrb.read_xray_binaries(papers=[],
            lmxb=[],
            hmxb=[],
            watchdog=[
                watchdog(
                    "B", names=["W"], ra=84.73, dec=-64.08,
                    distance=xrb.Quoted(8.0, 1.0, 1.0),
                ),
            ],
            blackcat=[],
        )  # fmt: skip # one object per line
        found = xrb.simbad_counterparts(found, simbad_list(), {}, unpositioned)
        (item,) = found.rows
        assert item.cloud is None
        assert xrb.galaxy_parents(found) == []

    def test_a_root_of_its_own(self):
        rows = [item for item in self.found().rows if item.source == "watchdog"]
        systems = build(
            Inputs(xray={item.main_id: item for item in rows}), FakeResolver({}, [])
        )
        root, lmc_x3 = systems.nodes.to_pylist()
        assert root["catalogue_ids"] == [
            {
                "catalogue": "watchdog",
                "release": "2016",
                "catalogue_id": "IGR J18175-1530",
            }
        ]
        assert root["sources"] == ["watchdog"]
        assert (lmc_x3["distance"], lmc_x3["distance_method"]) == (
            49000.0,
            "surface",
        )
        assert lmc_x3["distance_sources"] == ["magellanic-clouds"]

    def test_the_rows(self):
        (row,) = xrb.engine_rows(self.found(), "blackcat", frozenset()).to_pylist()
        assert (row["catalogue_id"], row["class"]) == ("Cen X-2", "X-ray binary")
        assert row["claims"] == [
            {
                "catalogue": "star-system",
                "release": "blackcat",
                "catalogue_id": "Cen X-2",
            }
        ]


def unpositioned(ids: np.ndarray) -> np.ndarray:
    """No positionable DR4 row claims any Gaia DR3 id."""
    return np.zeros(len(ids), bool)


def simbad_list(*objects: tuple[int, str, float, float, str | None]) -> SimbadList:
    return SimbadList(
        {
            oid: SimbadObject(oid, main, ra, dec, gaia=gaia)
            for oid, main, ra, dec, gaia in objects
        },
        {},
        {},
        frozenset(),
        frozenset(),
        frozenset(),
    )


class TestSimbad:
    """A binary that Gaia does not see is the SIMBAD row of its Main_ID or an
    alias, else the one SIMBAD row within 1″: that object is the binary, with
    its ID."""

    @staticmethod
    def found(*objects, rows=None) -> xrb.XrayBinaries:
        stars = simbad_list(*objects)
        positions = {str(oid): (ra, dec) for oid, _, ra, dec, _ in objects if oid != 99}
        return xrb.simbad_counterparts(
            binaries(), stars, rows or positions, unpositioned
        )

    def test_by_main_id(self):
        far = (5, "MAXI   J1305-704", 50.0, 50.0, None)
        found = self.found(far)
        assert [item.simbad for item in found.rows] == [0, 0, 5]
        assert found.counts[f"{FORTIN_LMXB}: SIMBAD objects, by name"] == 1

    def test_by_an_alias_of_a_black_hole_that_fortin_lacks(self):
        """SIMBAD's LMC X-3 lies 2.2″ from WATCHDOG's 4U 0538-641."""
        arcsec = 1 / 3600
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[],
            hmxb=[],
            watchdog=[
                watchdog("A", names=["4U 0538-641", "LMC X-3"], ra=84.73, dec=-64.08)
            ],
            blackcat=[],
        )
        assert found.rows[0].aliases == ("LMC X-3",)
        stars = simbad_list((5, "X LMC X-3", 84.73, -64.08 + 2.2 * arcsec, None))
        positions = {"5": (84.73, -64.08 + 2.2 * arcsec)}
        (item,) = xrb.simbad_counterparts(found, stars, positions, unpositioned).rows
        assert (item.simbad, item.cloud) == (5, "LMC")
        far = {"5": (84.73, -64.08 + 31 * arcsec)}
        assert (
            xrb.simbad_counterparts(found, stars, far, unpositioned).rows[0].simbad == 0
        )

    def test_a_name_that_another_binary_took_tries_the_next(self):
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[],
            hmxb=[],
            watchdog=[
                watchdog("A", names=["X-1"], ra=10.0, dec=20.0),
                watchdog("A", names=["X-9", "X-1", "X-2"], ra=10.0, dec=20.0),
                watchdog("A", names=["X-3", "X-2"], ra=10.0, dec=20.0),
            ],
            blackcat=[],
        )
        stars = simbad_list((5, "X-1", 10.0, 20.0, None), (6, "X-2", 10.0, 20.0, None))
        positions = {"5": (10.0, 20.0), "6": (10.0, 20.0)}
        found = xrb.simbad_counterparts(found, stars, positions, unpositioned)
        assert [item.simbad for item in found.rows] == [5, 6, 0]

    def test_by_position_when_one_row_is_there(self):
        arcsec = 1 / 3600
        found = self.found((5, "Cyg X-3", 10.0, 20.0 + 0.5 * arcsec, None))
        assert found.rows[2].simbad == 5
        found = self.found(
            (5, "A", 10.0, 20.0 + 0.5 * arcsec, None),
            (6, "B", 10.0, 20.0 - 0.5 * arcsec, None),
        )
        assert found.rows[2].simbad == 0
        found = self.found((5, "A", 10.0, 20.0 + 1.5 * arcsec, None))
        assert found.rows[2].simbad == 0
        assert found.counts[f"{FORTIN_LMXB}: systems of their own"] == 1

    def test_within_the_simbad_position_error(self):
        """SIMBAD puts 1E 1740.7-2942 1.9″ from Fortin, with an error of 5″."""
        arcsec = 1 / 3600
        stars = simbad_list((5, "2E 3938", 10.0, 20.0 + 1.9 * arcsec, None))
        positions = {"5": (10.0, 20.0 + 1.9 * arcsec)}
        found = xrb.simbad_counterparts(binaries(), stars, positions, unpositioned)
        assert found.rows[2].simbad == 0
        stars.objects[5].row = {"coo_err_maj": "5000.0"}
        found = xrb.simbad_counterparts(binaries(), stars, positions, unpositioned)
        assert found.rows[2].simbad == 5
        stars.objects[5].row = {"coo_err_maj": "600000.0"}
        far = {"5": (10.0, 20.0 + 31 * arcsec)}
        assert (
            xrb.simbad_counterparts(binaries(), stars, far, unpositioned).rows[2].simbad
            == 0
        )

    def test_only_a_row_of_the_run_and_not_a_seen_binarys_star(self):
        """The Gaia-seen GRO J0422+32's star is no other binary's."""
        assert self.found((99, "MAXI J1305-704", 10.0, 20.0, None)).rows[2].simbad == 0
        seen = (5, "MAXI J1305-704", 10.0, 20.0, "172650748928103552")
        assert self.found(seen).rows[2].simbad == 0

    def test_the_row_claims_the_simbad_object(self):
        found = self.found((5, "MAXI J1305-704", 10.0, 20.0, None))
        rows = xrb.engine_rows(found, FORTIN_LMXB, HELD).to_pylist()
        assert rows[2]["claims"] == [
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "5"}
        ]
        assert rows[2]["distance_catalogue"] is None
        pairs, held = xrb.system_pairs(found)
        assert pairs["system"].to_pylist() == ["V* V518 Per", "MAXI J1305-704"]
        assert pairs["gaia1"].to_pylist() == [172650748928103552, None]
        assert set(held) == {"V* V518 Per", "4U 1700+24", "MAXI J1305-704"}

    def test_its_point_holds_the_pair_and_no_root_is_minted(self):
        found = self.found((5, "MAXI J1305-704", 10.0, 20.0, None))
        pairs, held = xrb.system_pairs(found)
        resolver = FakeResolver(
            {
                ("gaia", "dr3", "172650748928103552"): 70,
                ("simbad", "oid", "5"): 80,
            },
            [fact(70, 65.43, 32.9, 13.0), fact(80, 10.0, 20.0, 15.0)],
        )
        systems = build(Inputs(orbits=pairs, xray=held), resolver)
        points = systems.nodes.filter(systems.nodes["point"]).to_pylist()
        assert sorted(p["key"] for p in points) == [70, 80]
        assert not systems.xray_nodes
        found = drawn.draw(systems, Inputs(orbits=pairs, xray=held), resolver)
        assert found.xray_points == {"V* V518 Per", "MAXI J1305-704"}

    def test_a_point_of_two_stars_that_is_a_binary_is_an_x_ray_binary(self):
        """The point of a binary is the X-ray binary, also where it holds a
        pair of another source. A point of three stars stays a multiple
        star, and a point of no binary or of a binary whose compact object is
        a star a binary star."""
        found = self.found((5, "MAXI J1305-704", 10.0, 20.0, None))
        pairs, held = xrb.system_pairs(found)
        resolver = FakeResolver(
            {
                ("gaia", "dr3", "172650748928103552"): 70,
                ("simbad", "oid", "5"): 80,
            },
            [fact(70, 65.43, 32.9, 13.0), fact(80, 10.0, 20.0, 15.0)],
        )
        systems = build(Inputs(orbits=pairs, xray=held), resolver)
        nodes = systems.nodes
        stars = pc.if_else(pc.equal(nodes["key"], 80), 3, nodes["stars"])
        at = nodes.schema.get_field_index("stars")
        systems = replace(systems, nodes=nodes.set_column(at, "stars", stars))
        item = found.rows[0]
        keyed = [(item, 70), (item, 80), (item, 0)]
        classed = systems_ingest._xray_classes(systems, keyed)
        points = classed.nodes.filter(classed.nodes["point"])
        assert dict(zip(*points.select(["key", "class"]).to_pydict().values())) == {
            70: xrb.X_RAY_BINARY_CLASS,
            80: "binary star",
        }
        plain = systems_ingest._xray_classes(systems, [])
        assert set(plain.nodes["class"].to_pylist()) == {"binary star"}
        star = replace(item, compact=item.compact._replace(kind=xrb.STAR))
        kept = systems_ingest._xray_classes(systems, [(star, 70)])
        assert set(kept.nodes["class"].to_pylist()) == {"binary star"}


def near(*stars: tuple[int, float]) -> list[xrb.Near]:
    return [xrb.Near(frozenset({gaia}), separation) for gaia, separation in stars]


class TestCounterparts:
    """Fortin's Gaia DR3 counterpart is the one Gaia star within 2″, else the
    binary is not seen by Gaia."""

    @staticmethod
    def kept(found: list[xrb.Near]) -> int:
        one = xrb.read_xray_binaries(
            papers=[],
            lmxb=[fortin(Main_ID="A", Gaia_ID=11)],
            hmxb=[],
            watchdog=[],
            blackcat=[],
        )
        return xrb.keep_counterparts(one, {0: found}).rows[0].gaia

    def test_the_one_star_there(self):
        assert self.kept(near((11, 0.3), (12, 2.5))) == 11

    def test_an_id_that_gaia_lacks(self):
        """A0620-00: Fortin's id lost a digit."""
        assert self.kept(near((12, 0.2))) == 0
        assert self.kept([]) == 0

    def test_a_neighbour_too_close_to_tell(self):
        """GX 339-4 and IGR J17091-3624: Fortin names a neighbour 1″ away."""
        assert self.kept(near((11, 0.0), (12, 1.1))) == 0

    def test_a_star_too_far(self):
        assert self.kept(near((11, 2.1))) == 0

    def test_a_dropped_star_takes_its_gaia_distance_with_it(self):
        values = {"Gaia_Distance": 3401.0, "Gaia_Distance_err_lo": -171.0}
        one = xrb.read_xray_binaries(
            papers=[],
            lmxb=[fortin(Main_ID="A", Gaia_ID=11, **values)],
            hmxb=[],
            watchdog=[],
            blackcat=[],
        )
        (kept,) = xrb.keep_counterparts(one, {0: near((11, 0.3))}).rows
        assert kept.distance is not None
        assert kept.distance[0] == pytest.approx(3401.0)
        assert kept.distance_method == GEOMETRIC
        (dropped,) = xrb.keep_counterparts(one, {0: near((12, 0.2))}).rows
        assert (dropped.distance, dropped.distance_method) == (None, None)
        assert dropped.facts["distance_catalogue"] is None

    def test_a_dropped_star_leaves_no_field_distance(self):
        """A point that is no member of its cluster then has no distance of
        that star to fall back on."""
        row = fortin(
            Main_ID="A",
            Gaia_ID=11,
            Gaia_Distance=1600.0,
            Other_Distance=8.0,
            Other_Distance_err=0.1,
            Other_Distance_ref="2021MNRAS.505.5957B",
            Globular_cluster="NGC 1",
        )
        one = xrb.read_xray_binaries(
            papers=[],
            lmxb=[row],
            hmxb=[],
            watchdog=[],
            blackcat=[],
            parallaxes={"ngc 1": (0.13, 0.01)},
        )
        assert one.rows[0].field_distance is not None
        (dropped,) = xrb.keep_counterparts(one, {0: near((12, 0.2))}).rows
        assert (dropped.distance_method, dropped.field_distance) == ("cluster", None)
        (alone,) = xrb.keep_cluster_members(
            xrb.XrayBinaries([dropped], Counter()), {0: (2.0, 0.1)}
        ).rows
        assert alone.distance is None

    def test_the_counts(self):
        found = xrb.keep_counterparts(binaries(), {0: near((172650748928103552, 0.1))})
        assert [item.gaia for item in found.rows] == [172650748928103552, 0, 0]
        assert found.counts[f"{FORTIN_LMXB}: seen by Gaia"] == 1
        assert found.counts[f"{FORTIN_LMXB}: not seen by Gaia"] == 2
        assert (
            found.counts[
                f"{FORTIN_LMXB}: Gaia counterparts dropped, not a Gaia star of the"
                " run there"
            ]
            == 1
        )


class TestHeld:
    """The point of a resolved binary holds the donor, which keeps its
    point's name, and the compact object, which a page names by the binary."""

    @staticmethod
    def systems(point_name: str) -> assemble.Systems:
        return assemble.Systems(
            pa.Table.from_pylist(
                [
                    {
                        "node": 1,
                        "key": 20,
                        "point": True,
                        "ra": 65.43,
                        "dec": 32.9,
                        "root": 1,
                        "depth": 0,
                    }
                ],
                schema=assemble.NODES,
            ),
            pa.Table.from_pylist(
                [
                    {
                        "node": 1,
                        "kind": assemble.ENTRY,
                        "source": FORTIN_LMXB,
                        "mass": 0.5,
                    },
                    {
                        "node": 1,
                        "kind": assemble.ENTRY,
                        "source": FORTIN_LMXB,
                        "known": ["x-ray"],
                    },
                ],
                schema=assemble.MEMBERS,
            ),
            pa.Table.from_pylist(
                [{"key": 20, "name": point_name}], schema=assemble.POINTS
            ),
            assemble.ABSORBED.empty_table(),
            DISTANCES.empty_table(),
            assemble.HOSTS.empty_table(),
            assemble.OVERLAPS.empty_table(),
            assemble.NAMES.empty_table(),
            assemble.EVENTS.empty_table(),
            Counter(),
            pa.array([20], pa.int64()).to_numpy(),
        )

    @staticmethod
    def draw(point_name: str) -> drawn.Drawn:
        pairs, held = xrb.system_pairs(binaries())
        return drawn.draw(
            TestHeld.systems(point_name),
            Inputs(orbits=pairs, xray=held),
            FakeResolver({}, []),
        )

    def test_the_members(self):
        found = self.draw("V518 Per")
        donor, compact = found.held.to_pylist()
        assert (donor["tag"], donor["own_name"], donor["class"]) == (
            "donor",
            "V518 Per",
            "star",
        )
        assert (compact["tag"], compact["own_name"], compact["class"]) == (
            "compact object",
            None,
            "black hole",
        )
        assert compact["class_basis"] == "candidate"
        assert donor["letter"] is None and compact["letter"] is None
        assert found.names == {1: "GRO J0422+32"}

    def test_a_gaia_number_is_no_name(self):
        donor = self.draw("Gaia DR4 123").held.to_pylist()[0]
        assert donor["own_name"] is None


class TestBuild:
    """The interior of a resolved binary's point is the binary's, before a
    Gaia orbit of the same point."""

    def test_the_binary_holds_its_point(self):
        xray, held = xrb.system_pairs(binaries())
        gaia = orbit_pairs(
            pa.table(
                {
                    "key": [70],
                    "nss_solution_type": ["SB1"],
                    "period": [0.2121],
                    "eccentricity": [0.0],
                    "m1": [0.5],
                    "m2": [3.0],
                }
            )
        )
        resolver = FakeResolver(
            {("gaia", "dr3", "172650748928103552"): 70},
            [fact(70, 65.43, 32.9, 13.0, parallax=0.4)],
        )
        systems = build(
            Inputs(orbits=pa.concat_tables([gaia, xray]), xray=held), resolver
        )
        points = systems.nodes.filter(systems.nodes["point"]).to_pylist()
        assert [(p["key"], p["evidence"]) for p in points] == [(70, FORTIN_LMXB)]
        entries = systems.members.filter(
            pc.equal(systems.members["node"], points[0]["node"])
        )
        assert entries["kind"].to_pylist() == ["entry"] * 2
        assert entries["source"].to_pylist() == [FORTIN_LMXB] * 2
        assert entries["known"].to_pylist() == [None, ["x-ray"]]
        # Webb et al. 2000's period, before the catalogue's 0.2121 d.
        assert entries["period"].to_pylist() == [None, pytest.approx(0.21216)]

    def test_the_donor_keeps_its_name_beside_the_binarys(self):
        """The binary's name is its point's, so the donor's own name, its
        point's before, is no longer the pair's."""
        found = TestHeld.draw("V518 Per")
        systems = TestHeld.systems("V518 Per")
        names = held_names(systems, found.held, found.names, Counter())
        assert names == ["V518 Per", None]
        assert held_names(systems, found.held, {}, Counter()) == [None, None]


class TestOnAnotherTree:
    """The MSC holds Aa and Ab of Aab and Ac on the point's own level A, as
    for γ Cas. A resolved binary at Ab's period makes Aa, Ab the pair."""

    @staticmethod
    def systems(period: float) -> assemble.Systems:
        systems = TestHeld.systems("Tiansi")
        msc = [
            {"node": 1, "kind": assemble.ENTRY, "source": "msc", **values}
            for values in (
                {"letter": "Aa", "label": "Aa", "inner": "Aab", "mass": 15.4},
                {"letter": "Ab", "label": "Ab", "inner": "Aab", "period": period},
                {"letter": "Ac", "label": "Ac", "inner": "A", "period": 21915.0},
            )
        ]
        return replace(
            systems, members=pa.Table.from_pylist(msc, schema=assemble.MEMBERS)
        )

    @staticmethod
    def draw(period: float) -> drawn.Drawn:
        pairs, held = xrb.system_pairs(binaries())
        return drawn.draw(
            TestOnAnotherTree.systems(period),
            Inputs(orbits=pairs, xray=held),
            FakeResolver({}, []),
        )

    def test_the_inner_pair_is_the_binary(self):
        found = self.draw(0.2121)
        assert found.counts["x-ray binaries on the inner pair of a point"] == 1
        assert found.orbits.select(["first", "second"]).to_pylist() == [
            {"first": 0, "second": 1}
        ]
        donor, compact = found.held.to_pylist()
        assert (donor["letter"], donor["class"], donor["dark"]) == ("Aa", "star", False)
        assert (compact["class"], compact["dark"]) == ("black hole", True)
        assert found.xray_points == frozenset({"V* V518 Per"})

    def test_the_point_keeps_its_name(self):
        assert self.draw(0.2121).names == {}

    def test_another_period_is_another_pair(self):
        found = self.draw(5.0)
        assert found.counts["x-ray binaries whose point holds another pair"] == 1
        assert found.xray_points == frozenset()

    def test_the_inner_pair_takes_the_orbits_of_every_source(self):
        """The binary takes the inner pair before the MSC's orbit of it
        reaches the point, which an MSC orbit alone could not."""
        found = self.draw(0.2121)
        pairs, held = xrb.system_pairs(binaries())
        drawer = drawn.Drawer(
            TestOnAnotherTree.systems(0.2121),
            Inputs(orbits=pairs, xray=held),
            FakeResolver({}, []),
        )
        assert found.counts["x-ray binaries on the inner pair of a point"] == 1
        (number,) = drawer.pairs
        msc = elements.Elements(
            source="msc", row=0, references=(), period=0.2121, a_au=None,
            a_arcsec=None, eccentricity=None, inclination=None, node=None,
            node_ascending=False, arg_periastron=None, omega_fixed=False,
            epoch=None, mean_anomaly=None, phase=None,
        )  # fmt: skip # the elements side by side
        assert not drawer._of_pair(number, msc)
        drawer.take_xray_inner()
        assert drawer._of_pair(number, msc)


class TestInsideATree:
    """The MSC gives the point of V518 Per the stars Aa and Ab of Aab and Ac,
    as for γ Cas. At Ab's period the binary is that inner pair, and the
    point keeps the MSC's three stars; at another period the binary's own
    pair holds the point."""

    @staticmethod
    def build(period: float) -> tuple[drawn.Drawn, assemble.Systems]:
        w = "04218+3254"
        msc = msc_nodes(
            [msc_comp(w, "A", HIP=1)],
            [
                msc_pair(w, "Aab", "Ac", "A", Sep=0.15, Sunit='"', P=60, Punit="y"),
                msc_pair(w, "Aa", "Ab", "Aab", P=period, Punit="d"),
            ],
            [],
        )
        pairs, held = xrb.system_pairs(binaries())
        resolver = FakeResolver(
            {("gaia", "dr3", "172650748928103552"): 70, ("hip", "2007", "1"): 70},
            [fact(70, 65.43, 32.9, 13.0)],
        )
        inputs = Inputs(msc=msc, orbits=pairs, xray=held)
        systems = build(inputs, resolver)
        return drawn.draw(systems, inputs, resolver), systems

    @staticmethod
    def sources(systems: assemble.Systems) -> list[str]:
        point = pc.equal(systems.nodes["key"], 70)
        (node,) = systems.nodes.filter(point)["node"].to_pylist()
        mine = pc.equal(systems.members["node"], node)
        return systems.members.filter(mine)["source"].to_pylist()

    def test_the_binary_is_the_inner_pair(self):
        found, systems = self.build(0.2121)
        assert self.sources(systems) == ["msc"] * 3
        assert systems.counts["fortin-lmxb: binaries inside a tree of more stars"] == 1
        assert found.counts["x-ray binaries on the inner pair of a point"] == 1
        assert "V* V518 Per" in found.xray_points

    def test_another_period_keeps_the_binary_pair(self):
        _, systems = self.build(5.0)
        assert self.sources(systems) == [FORTIN_LMXB] * 2


class TestResolved:
    """A compact object that no source names is resolved by a measured
    orbital period."""

    @staticmethod
    def resolved(**values) -> bool:
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[fortin(**values)], hmxb=[], watchdog=[], blackcat=[]
        ).rows
        assert found.compact.kind == "compact object"
        return found.resolved

    def test_a_measured_period(self):
        assert self.resolved(Period=5.0)

    def test_an_assumed_period(self):
        assert not self.resolved(Period=5.0, Period_flag=xrb.ASSUMED)

    def test_no_period(self):
        assert not self.resolved()


class TestDropped:
    """A pair whose point the builder does not find is counted apart from a
    point that holds another pair."""

    def test_no_point(self):
        pairs, held = xrb.system_pairs(binaries())
        resolver = FakeResolver({}, [])
        systems = build(Inputs(orbits=pairs, xray=held), resolver)
        found = drawn.draw(systems, Inputs(orbits=pairs, xray=held), resolver)
        assert found.counts["x-ray binaries that the builder holds on no point"] == 1
        assert not found.counts["x-ray binaries whose point holds another pair"]
        assert found.xray_points == frozenset()


BLACKCAT_PAGE = """
<tbody><tr style=font-weight:bold>
  <td class="column-id-list"><a href="info.php?id=71">71</a></td>
  <td class="column-name-list"><a href="info.php?id=71">Swift J1727.8-1613 <br>
     </a></td>
  <td class="column-coord-list">17:27:43.31 </td>
  <td class="column-coord-list">-16:12:19.23 </td>
  <td class="column-gal-list">008.6416052</td><td class="column-gal-list">10.25</td>
  <td class="column-mout-list">i'=12.57&plusmn;0.01</td>
  <td class="column-mqui-list">i=19.41&plusmn;0.2</td>
  <td class="column-dist-list">3.4&plusmn;0.3 </td>
  <td class="column-fx-list">1.65E-07 </td>
  <td class="column-porb-list">10.804&plusmn;0.001</td>
</tr></tbody>
<tbody><tr style=font-weight:bold>
  <td class="column-id-list">2</td>
  <td class="column-name-list"><a>MAXI J1305-704 <br> (N. Mus 2012 = V9 Mus)</a></td>
  <td>13:06:55.30</td><td>-70:27:05.11</td><td></td><td></td><td></td><td></td>
  <td>&gt;3</td><td></td><td></td>
</tr></tbody>
"""


class TestOnlineBlackcat:
    """The online catalogue's table, over the paper's."""

    def test_the_table(self, tmp_path):
        page = tmp_path / "transients.html"
        page.write_text(BLACKCAT_PAGE)
        swift, maxi = xrb._read_blackcat_online(page)
        assert swift["names"] == ["Swift J1727.8-1613"]
        assert swift["dynamical"] is True
        assert (swift["ra"], swift["dec"]) == pytest.approx(
            (261.930458, -16.205342), abs=1e-6
        )
        assert swift["distance"] == xrb.Quoted(3.4, 0.3, 0.3)
        assert swift["peak_flux"] == 1.65e-07
        assert swift["outburst"] == {"mag": 12.57, "error": 0.01, "band": "i'"}
        assert swift["quiescent"] == {"mag": 19.41, "error": 0.2, "band": "i"}
        assert (maxi["outburst"], maxi["quiescent"]) == (None, None)
        assert maxi["names"] == ["MAXI J1305-704", "N. Mus 2012", "V9 Mus"]
        assert (maxi["distance"], maxi["peak_flux"]) == (None, None)

    def test_the_online_table_comes_before_the_paper(self, tmp_path, monkeypatch):
        page = tmp_path / "transients.html"
        page.write_text(BLACKCAT_PAGE)
        red = (0.9, None, None)
        paper = [
            blackcat(
                False,
                names=["MAXI J1305-704", "V9 Mus"],
                ra=196.73,
                dec=-70.45,
                year=2012,
                distance=xrb.Quoted(7.5, 1.6, 1.6),
                reddening=red,
            ),
            # Only in the paper's table of photometry: no position.
            blackcat(
                None,
                names=["SWIFT J1727.8-1613"],
                ra=None,
                dec=None,
                quiescent={"mag": 20.0, "error": None, "band": "R"},
                reddening=red,
            ),
            blackcat(None, names=["Nowhere"], ra=None, dec=None),
        ]
        monkeypatch.setattr(xrb, "_read_blackcat_paper", lambda directory: paper)
        maxi, swift = xrb.read_blackcat(tmp_path, page)
        # The paper's name stays first: it is the catalogue id.
        assert maxi["names"] == ["MAXI J1305-704", "V9 Mus", "N. Mus 2012"]
        assert maxi["dynamical"] is True
        assert (maxi["ra"], maxi["year"]) == (pytest.approx(196.730417), 2012)
        # The online distance is a limit: the paper's measurement stays.
        assert maxi["distance"] == xrb.Quoted(7.5, 1.6, 1.6)
        assert maxi["reddening"] == red
        assert swift["names"] == ["SWIFT J1727.8-1613", "Swift J1727.8-1613"]
        assert swift["distance"] == xrb.Quoted(3.4, 0.3, 0.3)
        # The online magnitude comes before the paper's.
        assert swift["quiescent"] == {"mag": 19.41, "error": 0.2, "band": "i"}
        assert swift["reddening"] == red

    def test_a_transient_only_online(self, tmp_path, monkeypatch):
        page = tmp_path / "transients.html"
        page.write_text(BLACKCAT_PAGE)
        monkeypatch.setattr(xrb, "_read_blackcat_paper", lambda directory: [])
        swift, maxi = xrb.read_blackcat(tmp_path, page)
        assert swift["outburst"] == {"mag": 12.57, "error": 0.01, "band": "i'"}
        assert (maxi["reddening"], maxi["inclination"]) == (None, None)


def write_cds(directory: Path, tables: dict[str, tuple[tuple, list[dict]]]) -> Path:
    """A ReadMe and its data files. A table gives its fields, each a label
    and a format, and its rows by label."""
    directory.mkdir()
    readme = []
    for name, (fields, rows) in tables.items():
        readme += [
            f"Byte-by-byte Description of file: {name}",
            "-" * 80,
            "Bytes",
            "-" * 80,
        ]
        starts, start = {}, 1
        for label, kind in fields:
            found = re.match(r"[A-Z](\d+)", kind)
            assert found is not None
            starts[label] = start
            end = start + int(found[1]) - 1
            readme.append(f"{start:4d}-{end:3d}  {kind:6s} ---  {label}  x")
            start = end + 2
        readme.append("-" * 80)
        lines = []
        for row in rows:
            line = [" "] * start
            for label, value in row.items():
                at = starts[label] - 1
                line[at : at + len(str(value))] = str(value)
            lines.append("".join(line))
        (directory / name).write_text("\n".join(lines) + "\n", encoding="latin-1")
    (directory / README).write_text("\n".join(readme) + "\n")
    return directory


WATCHDOG_TABLES = {
    "table12.dat": (
        (
            ("Name", "A22"), ("OName", "A20"), ("Class", "A1"), ("Type", "A11"),
            ("RAh", "I2"), ("RAm", "I2"), ("RAs", "F6.3"), ("DE-", "A1"),
            ("DEd", "I2"), ("DEm", "I2"), ("DEs", "F6.3"), ("Obs.Y", "I4"),
        ),
        [
            {"Name": "1A 0620-00", "Class": "A", "Type": "BH,T", "RAh": 6,
             "RAm": 22, "RAs": 44.5, "DE-": "-", "DEd": 0, "DEm": 20, "DEs": 44.7},
            {"Name": "GS 1124-684", "Class": "A", "Type": "BH,T", "RAh": 11,
             "RAm": 26, "RAs": 26.6, "DE-": "-", "DEd": 68, "DEm": 40, "DEs": 32.6},
            {"Name": "4U 2030+40", "Class": "B", "Type": "BHC,P", "RAh": 20,
             "RAm": 32, "RAs": 25.8, "DE-": "+", "DEd": 40, "DEm": 57, "DEs": 27.9},
            {"Name": "MWC 656", "Class": "B", "Type": "BHC,P", "RAh": 22,
             "RAm": 42, "RAs": 57.3, "DE-": "+", "DEd": 44, "DEm": 43, "DEs": 18.3},
        ],
    ),
    "table13.dat": (
        (
            ("Name", "A22"), ("Dist1", "F5.2"), ("B_Dist", "F4.1"),
            ("e_Dist", "F4.2"), ("l_i", "A1"), ("i", "F5.2"), ("B_i", "F4.1"),
            ("e_i", "F4.2"), ("e_i2", "F4.1"),
        ),
        [
            {"Name": "1A 0620-00", "Dist1": 1.06, "e_Dist": 0.12, "i": 51.0,
             "e_i": 0.9},
            {"Name": "GS 1124-684", "Dist1": 5.89, "e_Dist": 0.26, "i": 54.0,
             "B_i": 65.0},
            {"Name": "4U 2030+40", "Dist1": 7.4, "e_Dist": 1.1, "i": 43.0,
             "e_i": 9.0, "e_i2": 11.0},
            {"Name": "MWC 656", "Dist1": 2.6, "e_Dist": 0.6, "l_i": ">", "i": 66.0},
        ],
    ),
    "table14.dat": (
        (("Name", "A22"), ("tBeg", "F7.1"), ("tEnd", "F7.1"), ("ID", "A10")),
        [],
    ),
    "table9.dat": (
        (
            ("Name", "A22"), ("<Lbol>t", "F10.5"), ("E_<Lbol>t", "F9.5"),
            ("e_<Lbol>t", "F9.5"),
        ),
        [{"Name": "4U 2030+40", "<Lbol>t": 206.05, "E_<Lbol>t": 1.0,
          "e_<Lbol>t": 0.74}],
    ),
}  # fmt: skip # the fields and the rows side by side
BLACKCAT_TABLES = {
    "tablea2.dat": (
        (
            ("Name", "A22"), ("FX", "E8.3"), ("BandOut", "A4"), ("l_magOut", "A1"),
            ("magOut", "F6.3"), ("e_magOut", "F4.2"), ("n_magOut", "A1"),
            ("BandQui", "A2"), ("l_magQui", "A2"), ("magQui", "F6.3"),
            ("e_magQui", "F5.3"), ("l_E(B-V)", "A2"), ("E(B-V)", "F6.3"),
            ("E(B-V)u", "F4.2"),
        ),
        [
            {"Name": "3A 0620-003", "FX": "2.65E-06", "BandOut": "V",
             "l_magOut": "~", "magOut": 11.12, "BandQui": "R", "l_magQui": "=",
             "magQui": 17.12, "e_magQui": 0.04, "E(B-V)": 0.35},
            {"Name": "GRS 1915+105", "BandOut": "K", "l_magOut": "=",
             "magOut": 11.4, "n_magOut": "N", "BandQui": "I", "l_magQui": "~",
             "magQui": 23.7, "e_magQui": 0.4, "l_E(B-V)": ">>", "E(B-V)": 6.45},
            {"Name": "1H 1659-487", "BandOut": "V", "l_magOut": "=",
             "magOut": 14.7, "e_magOut": 0.1, "BandQui": "r~", "magQui": 19.9,
             "e_magQui": 0.1, "E(B-V)": 1.2},
            {"Name": "SAX J1819.3-2525", "BandOut": "V", "l_magOut": "=",
             "magOut": 8.756, "BandQui": "R", "l_magQui": ">~", "magQui": 20.0,
             "E(B-V)": 0.32, "E(B-V)u": 0.38},
        ],
    ),
    "tablea4.dat": (
        (("Name", "A18"), ("l_i", "A2"), ("i", "F4.1"), ("e_i", "F3.1"), ("iu", "I2")),
        [
            {"Name": "3A 0620-003", "i": 51.0, "e_i": 0.9},
            {"Name": "GRS 1915+105", "i": 66.0, "e_i": 2.0},
            {"Name": "1H 1659-487"},
            {"Name": "SAX J1819.3-2525", "l_i": "<=", "i": 79.0},
        ],
    ),
    "tablea1.dat": (
        (
            ("Year", "I4"), ("Name", "A22"), ("f_Name", "A1"), ("Ctp", "A30"),
            ("RAh", "I2"), ("RAm", "I2"), ("RAs", "F5.2"), ("DE-", "A1"),
            ("DEd", "I2"), ("DEm", "I2"), ("DEs", "F4.1"), ("l_Dist", "A1"),
            ("Dist", "F5.2"), ("e_Dist", "F4.2"), ("u_Dist", "A1"),
        ),
        [
            {"Year": 1975, "Name": "3A 0620-003", "f_Name": "*",
             "Ctp": "(N. Mon 1975=V616 Mon)", "RAh": 6, "RAm": 22, "RAs": 44.5,
             "DE-": "-", "DEd": 0, "DEm": 20, "DEs": 44.7, "Dist": 1.06,
             "e_Dist": 0.12},
            {"Year": 1992, "Name": "GRS 1915+105", "RAh": 19, "RAm": 15,
             "RAs": 11.55, "DE-": "+", "DEd": 10, "DEm": 56, "DEs": 44.8,
             "l_Dist": ">", "Dist": 6.0},
            {"Year": 1972, "Name": "1H 1659-487", "RAh": 17, "RAm": 2,
             "RAs": 49.38, "DE-": "-", "DEd": 48, "DEm": 47, "DEs": 23.2},
        ],
    ),
}  # fmt: skip # the fields and the rows side by side


class TestDiskFacts:
    """What the accretion disk reads: the inclination, the magnitudes, the
    reddening, the mean luminosity and the period in days."""

    def test_watchdogs_tables(self, tmp_path):
        found = {
            item["names"][0]: item
            for item in xrb.read_watchdog(write_cds(tmp_path / "w", WATCHDOG_TABLES))
        }
        assert found["1A 0620-00"]["inclination"] == pytest.approx((51.0, 50.1, 51.9))
        assert found["GS 1124-684"]["inclination"] == (None, 54.0, 65.0)
        # The first error is the lower one.
        assert found["4U 2030+40"]["inclination"] == (43.0, 34.0, 54.0)
        assert found["MWC 656"]["inclination"] == (None, 66.0, None)
        assert found["4U 2030+40"]["luminosity"] == pytest.approx(
            (2.0605e38, 2.0531e38, 2.0705e38)
        )
        assert found["1A 0620-00"]["luminosity"] is None

    def test_blackcats_tables(self, tmp_path):
        rows = xrb._read_blackcat_paper(write_cds(tmp_path / "b", BLACKCAT_TABLES))
        a0620, grs, gx, v4641 = rows
        assert a0620["names"] == ["3A 0620-003", "N. Mon 1975", "V616 Mon"]
        assert (a0620["dynamical"], a0620["year"]) == (True, 1975)
        assert a0620["distance"] == xrb.Quoted(1.06, 0.12, 0.12)
        assert a0620["outburst"] == {"mag": 11.12, "error": None, "band": "V"}
        assert a0620["quiescent"] == {"mag": 17.12, "error": 0.04, "band": "R"}
        assert a0620["reddening"] == (0.35, None, None)
        assert a0620["peak_flux"] == 2.65e-06
        assert a0620["inclination"] == pytest.approx((51.0, 50.1, 51.9))
        # A magnitude that is not in the AB system, and limits on E(B−V) and
        # on the distance.
        assert (grs["outburst"], grs["distance"]) == (None, None)
        assert grs["reddening"] == (None, 6.45, None)
        assert grs["quiescent"]["band"] == "I"
        # The sign in the band's column.
        assert gx["quiescent"] == {"mag": 19.9, "error": 0.1, "band": "r"}
        assert gx["inclination"] is None
        # Only in the table of photometry: a limit, a range of E(B−V), and a
        # limit on i.
        assert (v4641["names"], v4641["ra"]) == (["SAX J1819.3-2525"], None)
        assert v4641["quiescent"] is None
        assert v4641["reddening"] == pytest.approx((None, 0.32, 0.38))
        assert v4641["inclination"] == (None, None, 79.0)

    @pytest.mark.parametrize(
        ("text", "band"),
        [
            ("V∼", "V"),
            ("i’=", "i'"),
            ("r>", None),
            ("i’≥", None),
            ("K (not AB)=", None),
        ],
    )
    def test_a_magnitude_of_the_online_table(self, text, band):
        found = xrb._magnitude(text, 16.1, None)
        assert (found and found["band"]) == band

    def test_the_tightest_inclination_wins(self):
        value, wide = (51.0, 50.1, 51.9), (63.7, 58.5, 68.9)
        span, alone, limit = (None, 10.0, 50.0), (90.0, None, None), (None, 47.0, None)

        def picked(of_watchdog, of_blackcat):
            found = xrb._inclination(
                None,
                watchdog("A", inclination=of_watchdog),
                blackcat(True, inclination=of_blackcat),
            )
            return found.get("inclination_source")

        assert picked(wide, value) == "blackcat"
        assert picked(wide, span) == "watchdog"
        assert picked(span, alone) == "watchdog"
        assert picked(limit, alone) == "blackcat"
        # WATCHDOG first among equals.
        assert picked(value, value) == "watchdog"
        assert picked(None, limit) == "blackcat"
        assert picked(None, None) is None

    def test_a_papers_inclination_comes_first(self):
        tight = watchdog("A", inclination=(80.1, 75.0, 85.2))
        found = xrb._inclination(Inclination("p", Value(67.0, 3.0, 1.0)), tight, None)
        assert found == {
            "inclination": 67.0,
            "inclination_lower": 66.0,
            "inclination_upper": 70.0,
            "inclination_source": "literature",
            "inclination_reference": "p",
        }
        ranged = xrb._inclination(Inclination("p", low=66.0, high=81.0), tight, None)
        assert [ranged[f"inclination{end}"] for end in ("", "_lower", "_upper")] == [
            None,
            66.0,
            81.0,
        ]

    def test_the_facts_of_a_binary(self):
        row = fortin(Main_ID="W", Compact="BH", Period=7.752336, Period_err=0.24)
        of_watchdog = watchdog(
            "A", inclination=(None, 54.0, 65.0), luminosity=(2e37, 1e37, 3e37)
        )
        of_blackcat = blackcat(
            True,
            names=["W"],
            outburst={"mag": 11.12, "error": None, "band": "V"},
            quiescent={"mag": 17.12, "error": 0.04, "band": "R"},
            reddening=(None, 0.32, 0.38),
            inclination=(90.0, None, None),
        )
        (found,) = xrb.read_xray_binaries(
            papers=[],
            lmxb=[row],
            hmxb=[],
            watchdog=[of_watchdog],
            blackcat=[of_blackcat],
        ).rows
        (served,) = xrb.engine_rows(
            xrb.XrayBinaries([found], Counter()), FORTIN_LMXB, frozenset()
        ).to_pylist()
        # Fortin's low-mass catalogue gives hours.
        assert served["orbital_period"] == pytest.approx(0.323014)
        assert served["orbital_period_error"] == pytest.approx(0.01)
        assert [served[f"inclination{end}"] for end in ("", "_lower", "_upper")] == [
            None,
            54.0,
            65.0,
        ]
        assert served["inclination_source"] == "watchdog"
        assert served["inclination_reference"] is None
        assert served["orbital_period_assumed"] is False
        assert served["mean_luminosity"] == 2e37
        assert served["mean_luminosity_upper"] == 3e37
        assert (served["outburst_mag"], served["outburst_band"]) == (
            pytest.approx(11.12),
            "V",
        )
        assert served["quiescent_mag_error"] == pytest.approx(0.04)
        assert served["quiescent_band"] == "R"
        assert [served[f"reddening{end}"] for end in ("", "_lower", "_upper")] == [
            None,
            pytest.approx(0.32),
            pytest.approx(0.38),
        ]
        assert (served["disk_axis"], served["disk_axis_kind"]) == (None, None)

    def test_fortins_assumed_values_are_flagged(self):
        row = fortin(Compact="BH", Period=13.0, Period_flag=2, Mo=0.66, Mo_flag=2)
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        ).rows
        assert found.facts["orbital_period"] == pytest.approx(13 / 24)
        assert found.facts["orbital_period_assumed"] is True
        assert found.facts["donor_mass_assumed"] is True

    def test_the_high_mass_catalogue_gives_days(self):
        row = fortin(Main_ID="X", Compact="BH", Period=5.5998)
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[], hmxb=[row], watchdog=[], blackcat=[]
        ).rows
        assert found.facts["orbital_period"] == 5.5998

    def test_a_papers_axis(self, monkeypatch):
        axis = Axis(("doe_2020", "roe_2021"), Kind.JET, 25.0, 1.5)
        monkeypatch.setitem(xrb.AXES, (*LMXB_CATALOGUE, "X"), axis)
        binaries = xrb.read_xray_binaries(
            papers=[], lmxb=[fortin()], hmxb=[], watchdog=[], blackcat=[]
        )
        (served,) = xrb.engine_rows(binaries, FORTIN_LMXB, frozenset()).to_pylist()
        assert (served["disk_axis"], served["disk_axis_error"]) == (25.0, 1.5)
        assert served["disk_axis_kind"] == "jet"
        assert served["disk_axis_references"] == ["doe_2020", "roe_2021"]

    def test_every_paper_key_names_a_binary_of_its_catalogue(self):
        keys = {
            *xrb.AXES,
            *xrb.INCLINATIONS,
            *xrb.MEASUREMENTS,
            *xrb.DISTANCES,
            *xrb.OTHER_STARS,
            *xrb.OTHER_COUNTERPARTS,
        }
        assert {key[:2] for key in keys} <= set(xrb.CATALOGUES.values())


class TestMassRange:
    """A black hole whose mass is a range takes its middle; a limit gives
    none. The row keeps the range."""

    @staticmethod
    def of(*papers: Measurement, monkeypatch) -> xrb.XrayBinary:
        monkeypatch.setitem(xrb.MEASUREMENTS, (*LMXB_CATALOGUE, "X"), papers)
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[fortin(Compact="BH")], hmxb=[], watchdog=[], blackcat=[]
        ).rows
        return found

    def test_a_range(self, monkeypatch):
        found = self.of(Measurement("p", low=6.9, high=8.2), monkeypatch=monkeypatch)
        assert found.compact_mass == pytest.approx(7.55)
        assert found.mass_from_range
        assert "compact_mass" not in found.facts
        assert found.facts["compact_mass_upper"] == 8.2

    def test_a_limit(self, monkeypatch):
        found = self.of(Measurement("p", low=5.01), monkeypatch=monkeypatch)
        assert found.compact_mass is None and not found.mass_from_range

    def test_a_value(self, monkeypatch):
        found = self.of(Measurement("p", mass=Value(9.0, 0.2)), monkeypatch=monkeypatch)
        assert found.compact_mass == 9.0 and not found.mass_from_range

    def test_the_held_star_says_so(self, monkeypatch):
        key = (*LMXB_CATALOGUE, "MAXI J1305-704")
        papers = (Measurement("p", low=6.9, high=8.2),)
        monkeypatch.setitem(xrb.MEASUREMENTS, key, papers)
        _, held = xrb.system_pairs(binaries())
        systems = TestRootOfItsOwn.systems()
        found = drawn.draw(systems, Inputs(xray=held), FakeResolver({}, []))
        donor, compact = found.held.to_pylist()
        assert compact["mass"] == pytest.approx(7.55)
        assert (donor["assumed"], compact["assumed"]) == ([], ["mass"])
        assert {"source": "literature", "reference": "p"} in compact["references"]


class TestPaperOrbit:
    """A paper's period and donor mass come before the catalogue's. The
    donor's mass comes with its paper's mass, range or limit of the compact
    object."""

    KEY = (*LMXB_CATALOGUE, "X")

    @staticmethod
    def read(**values) -> xrb.XrayBinary:
        (found,) = xrb.read_xray_binaries(
            papers=[],
            lmxb=[fortin(Compact="BH", **values)],
            hmxb=[],
            watchdog=[],
            blackcat=[],
        ).rows
        return found

    def test_the_papers_period(self, monkeypatch):
        paper = Ephemeris(
            "p", Value(2454454.9964, 0.0011), "HJD", Event.DONOR_IN_FRONT,
            Value(1.7048089, 0.0000011),
        )  # fmt: skip # the ephemeris on two lines
        monkeypatch.setitem(xrb.EPHEMERIDES, self.KEY, paper)
        facts = self.read(Period=40.0, Period_err=0.5, Period_flag=xrb.ASSUMED).facts
        assert facts["orbital_period"] == 1.7048089
        assert facts["orbital_period_error"] == 0.0000011
        assert not facts["orbital_period_assumed"]
        assert facts["orbital_period_reference"] == "p"

    def test_the_catalogues_period(self):
        facts = self.read(Period=24.0).facts
        assert facts["orbital_period"] == 1.0
        assert "orbital_period_reference" not in facts

    def test_the_catalogues_spin_period(self):
        """The spin period cites Fortin's bibcode, and no reference without
        a spin period."""
        facts = self.read(
            Spin_period=1.2, Spin_period_err=0.1, Spin_period_ref="1998ApJ...123L...4X "
        ).facts
        assert (facts["spin_period"], facts["spin_period_error"]) == (1.2, 0.1)
        assert facts["spin_period_reference"] == {
            "source": FORTIN_LMXB,
            "reference": "1998ApJ...123L...4X",
        }
        assert self.read(Spin_period_ref="x").facts["spin_period_reference"] is None

    def test_the_donor_of_the_papers_mass(self, monkeypatch):
        paper = Measurement("p", mass=Value(6.98, 0.56), donor=Value(3.63, 0.57))
        monkeypatch.setitem(xrb.MEASUREMENTS, self.KEY, (paper,))
        found = self.read(Mo=1.0, Mo_flag=xrb.ASSUMED)
        assert found.donor_mass == found.facts["donor_mass"] == 3.63
        assert not found.facts["donor_mass_assumed"]
        assert found.facts["donor_mass_reference"] == "p"

    def test_the_row_serves_the_papers(self, monkeypatch):
        paper = Measurement("p", mass=Value(6.98, 0.56), donor=Value(3.63, 0.57))
        monkeypatch.setitem(xrb.MEASUREMENTS, self.KEY, (paper,))
        monkeypatch.setitem(xrb.EPHEMERIDES, self.KEY, TestEphemeris.ephemeris(
            Event.DONOR_IN_FRONT, 1e-8
        ))  # fmt: skip # the table and its key
        binaries = xrb.read_xray_binaries(
            papers=[], lmxb=[fortin(Compact="BH")], hmxb=[], watchdog=[], blackcat=[]
        )
        (served,) = xrb.engine_rows(binaries, FORTIN_LMXB, frozenset()).to_pylist()
        assert (served["orbital_period"], served["orbital_period_reference"]) == (
            0.4,
            "torres_2019",
        )
        assert served["donor_mass_reference"] == "p"

    @pytest.mark.parametrize("high", [8.2, None])
    def test_the_donor_comes_with_a_range_or_a_limit(self, monkeypatch, high):
        paper = Measurement("p", low=6.9, high=high, donor=Value(0.5, 0.1))
        monkeypatch.setitem(xrb.MEASUREMENTS, self.KEY, (paper,))
        found = self.read(Mo=1.0)
        assert found.donor_mass == 0.5
        assert found.facts["donor_mass_reference"] == "p"

    def test_an_older_papers_donor_is_not_taken(self, monkeypatch):
        papers = (
            Measurement("old", mass=Value(10.0, 1.0), donor=Value(30.0, 3.0)),
            Measurement("new", mass=Value(9.0, 1.0)),
        )
        monkeypatch.setitem(xrb.MEASUREMENTS, self.KEY, papers)
        found = self.read(Mo=1.0)
        assert (found.compact_mass, found.donor_mass) == (9.0, 1.0)
        assert "donor_mass_reference" not in found.facts

    @pytest.mark.parametrize(
        ("names", "period", "donor", "mass"),
        [
            (["4U 0540-697", "LMC X-1"], 3.90917, 31.79, 10.91),
            (["4U 0538-641", "LMC X-3"], 1.7048089, 3.63, 6.98),
        ],
    )
    def test_the_clouds_black_holes_have_a_disk(self, names, period, donor, mass):
        """The tables give LMC X-1 and LMC X-3 the period and the donor's mass
        that WATCHDOG lacks: the export gives each a disk."""
        row = watchdog(
            "A",
            names=names,
            variability="persistent",
            luminosity=(2e38, 1.9e38, 2.1e38),
        )
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[], hmxb=[], watchdog=[row], blackcat=[]
        ).rows
        facts = found.facts
        assert (facts["orbital_period"], facts["donor_mass"]) == (period, donor)
        assert found.compact_mass == mass
        served = {name: facts.get(name) for name in disks.COLUMNS}
        record = disks.disk(served, found.compact_mass, 49590.0)
        assert isinstance(record, dict)
        assert record["state"] == "bright"
        assert {"inner_radius", "inclination"}.isdisjoint(record["assumed"])
        assert "outer_radius" in record["assumed"]

    def test_swift_j1727_has_a_period_and_no_mass(self):
        row = blackcat(True, names=["Swift J1727.8-1613"])
        (found,) = xrb.read_xray_binaries(
            papers=[], lmxb=[], hmxb=[], watchdog=[], blackcat=[row]
        ).rows
        assert found.facts["orbital_period"] == 0.45016
        assert found.facts["compact_mass_lower"] == 3.12
        assert found.compact_mass is None and found.donor_mass is None
        assert found.compact.status == "confirmed"


class TestInputs:
    def test_a_catalogue_not_downloaded(self, tmp_path):
        catalogues = {d.name: {} for d in xrb.INPUT_DIRS}
        (tmp_path / "metadata.json").write_text(json.dumps({"catalogues": catalogues}))
        parallaxes = tmp_path / "tablea1.tsv"
        parallaxes.write_text("")
        xrb.check_inputs(tmp_path, parallaxes)
        del catalogues["watchdog"]
        (tmp_path / "metadata.json").write_text(json.dumps({"catalogues": catalogues}))
        with pytest.raises(FileNotFoundError, match="watchdog"):
            xrb.check_inputs(tmp_path, parallaxes)

    def test_the_mean_parallaxes_not_downloaded(self, tmp_path):
        catalogues = {d.name: {} for d in xrb.INPUT_DIRS}
        (tmp_path / "metadata.json").write_text(json.dumps({"catalogues": catalogues}))
        with pytest.raises(FileNotFoundError, match="tablea1"):
            xrb.check_inputs(tmp_path, tmp_path / "tablea1.tsv")


class TestRootOfItsOwn:
    """A binary that Gaia does not see is a root at its catalogue position,
    which holds the donor and the compact object of a resolved one."""

    @staticmethod
    def systems() -> assemble.Systems:
        _, held = xrb.system_pairs(binaries())
        unseen = {k: v for k, v in held.items() if not v.gaia}
        return build(Inputs(xray=unseen), FakeResolver({}, []))

    def test_the_root(self):
        systems = self.systems()
        (root,) = systems.nodes.to_pylist()
        assert root["key"] == 0 and root["root"] == root["node"]
        assert (root["ra"], root["dec"], root["class"]) == (10.0, 20.0, "X-ray binary")
        assert root["catalogue_ids"] == [
            {
                "catalogue": "fortin-lmxb",
                "release": "2024",
                "catalogue_id": "MAXI J1305-704",
            }
        ]
        assert root["sources"] == [FORTIN_LMXB]
        assert systems.names["name"].to_pylist() == ["MAXI J1305-704"]
        assert systems.xray_nodes == {root["node"]: "MAXI J1305-704"}

    def test_the_held_stars(self):
        systems = self.systems()
        _, held = xrb.system_pairs(binaries())
        found = drawn.draw(systems, Inputs(xray=held), FakeResolver({}, []))
        donor, compact = found.held.to_pylist()
        assert (donor["tag"], donor["own_name"], donor["class"]) == (
            "donor",
            None,
            "star",
        )
        assert (compact["tag"], compact["class"]) == ("compact object", "black hole")
        assert donor["letter"] is None and compact["letter"] is None

    def test_the_catalogue_distance(self):
        row = fortin(
            Main_ID="MAXI J1305-704",
            Compact="BH",
            Other_Distance=7.5,
            Other_Distance_err=1.5,
            Other_Distance_flag=0,
        )
        found = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        )
        systems = build(
            Inputs(xray={"MAXI J1305-704": found.rows[0]}), FakeResolver({}, [])
        )
        (root,) = systems.nodes.to_pylist()
        assert root["distance"] == pytest.approx(7500.0)
        assert root["distance_method"] == "system-catalogue"
        assert root["distance_sources"] == [FORTIN_LMXB]

    def test_an_estimate(self):
        row = fortin(
            Main_ID="MAXI J1305-704",
            Compact="BH",
            Other_Distance=7.5,
            Other_Distance_flag=0,
        )
        found = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        )
        systems = build(
            Inputs(xray={"MAXI J1305-704": found.rows[0]}), FakeResolver({}, [])
        )
        (root,) = systems.nodes.to_pylist()
        assert root["distance"] == pytest.approx(7500.0)
        assert root["distance_method"] == "system-estimate"


class TestIngest:
    """An ingest: a binary whose counterpart is the one Gaia star there is
    its point; one that names a neighbour too close to tell, or an id that
    Gaia lacks, is a root of the System table with no Point source row."""

    @staticmethod
    def registry(tmp_path) -> tuple[Registry, Counter]:
        arcsec = 1 / 3600
        seen, neighbour, other = (
            source_id(200.0, -20.0, 1),
            source_id(100.0, 10.0, 1),
            source_id(100.0, 10.0, 2),
        )
        stars = {
            seen: (200.0, -20.0 + 0.3 * arcsec, 12.0, 0.5, 1.0),
            neighbour: (100.0, 10.0 + arcsec, 15.0, 0.2, 1.0),
            other: (100.0, 10.0, 16.0, 0.2, 1.0),
        }
        rows = [
            fortin(
                Main_ID="Seen", Gaia_ID=seen, RAdeg=200.0, DEdeg=-20.0, Compact="BH"
            ),
            fortin(
                Main_ID="Neighbour",
                Gaia_ID=neighbour,
                RAdeg=100.0,
                DEdeg=10.0,
                Compact="BH",
            ),
            fortin(Main_ID="Lost digit", Gaia_ID=99, RAdeg=150.0, DEdeg=5.0),
        ]
        root = tmp_path / "registry"
        counts = TestIngest.ingest(root, stars, rows)
        return Registry(root), counts

    @staticmethod
    def ingest(
        root, stars: dict, rows: list[dict], max_retired: int | None = None
    ) -> Counter:
        """An ingest of the Gaia rows `stars` and the Fortin rows `rows`, with
        its counts of the binaries."""
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [gaia_rows(run, stars)])
            found = xrb.read_xray_binaries(
                papers=[], lmxb=rows, hmxb=[], watchdog=[], blackcat=[]
            )
            found = xrb.gaia_counterparts(run, found)
            found = xrb.cluster_counterparts(run, found, {})
            pairs, held = xrb.system_pairs(found)
            inputs = Inputs(
                orbits=pairs,
                orbit_dr4_ids=np.zeros(pairs.num_rows, np.int64),
                xray=held,
            )
            added = systems_ingest.add_systems(run, inputs, None, True)
            assert added.plan.drawn is not None
            held = added.plan.drawn.xray_points
            rows = xrb.engine_rows(found, FORTIN_LMXB, held)
            run.add(xrb.SOURCES[FORTIN_LMXB], [rows])
            run.commit(max_retired)
        return found.counts

    def test_a_counterpart_with_no_row_of_the_run(self, tmp_path):
        """The counterpart has a registry ID but no row in the next ingest, as
        a Gaia row that the galaxies take as a nucleus. The star systems drop
        its ID, so the binary is a root of its own."""
        seen, other = source_id(200.0, -20.0, 1), source_id(100.0, 10.0, 1)
        star = (200.0, -20.0 + 0.3 / 3600, 12.0, 0.5, 1.0)
        rest = {other: (100.0, 10.0, 15.0, 0.2, 1.0)}
        rows = [
            fortin(Main_ID="Seen", Gaia_ID=seen, RAdeg=200.0, DEdeg=-20.0, Compact="BH")
        ]
        root = tmp_path / "registry"
        counts = self.ingest(root, {seen: star, **rest}, rows)
        assert counts[f"{FORTIN_LMXB}: seen by Gaia"] == 1
        # The star, and the donor and black hole that its point held.
        counts = self.ingest(root, rest, rows, max_retired=3)
        assert counts[f"{FORTIN_LMXB}: not seen by Gaia"] == 1
        registry = Registry(root)
        assert registry.lookup("gaia", "dr3", [str(seen)]).tolist() == [0]
        (binary,) = table(registry, X_RAY_BINARY.slug)["id"].to_pylist()
        system = {row["id"]: row for row in table(registry, SYSTEM.slug).to_pylist()}
        assert system[binary]["primary"] is None
        assert (system[binary]["ra"], system[binary]["dec"]) == (200.0, -20.0)

    def test_a_counterpart_that_fails_the_dr4_cut(self, tmp_path):
        """A DR4 row that fails the cut mints by the binary's row, as
        IGR J22014+6034's star (RUWE 3.5). Its point holds the pair, so the
        star systems class it an X-ray binary, and it is a node."""
        seen = source_id(200.0, -20.0, 1)
        stars = {seen: (200.0, -20.0 + 0.3 / 3600, 12.0, 0.5, 0.0)}
        rows = [
            fortin(Main_ID="Seen", Gaia_ID=seen, RAdeg=200.0, DEdeg=-20.0, Compact="BH")
        ]
        root = tmp_path / "registry"
        counts = self.ingest(root, stars, rows)
        assert counts[f"{FORTIN_LMXB}: seen by Gaia"] == 1
        assert counts[f"{FORTIN_LMXB}: Gaia counterparts that the binary mints"] == 1
        registry = Registry(root)
        (star,) = registry.lookup("gaia", "dr3", [str(seen)]).tolist()
        assert table(registry, X_RAY_BINARY.slug)["id"].to_pylist() == [star]
        assert table(registry, POINT_SOURCE.slug)["id"].to_pylist() == [star]
        system = table(registry, SYSTEM.slug).to_pylist()
        held = [row for row in system if row["parent"] == star]
        assert len(held) == 2
        meta = table(registry, METADATA.slug)
        point = meta.filter(pc.equal(meta["id"], star))
        assert point.select(["class", "class_source"]).to_pylist() == [
            {"class": xrb.X_RAY_BINARY_CLASS, "class_source": "star-systems"}
        ]
        assert assemble.is_node(point["class"], point["mask"]).tolist() == [True]

    def test_the_point_votes_with_its_catalogue_distance(self, tmp_path):
        """The binaries' pass comes after the systems, which take the
        catalogue distance from the binary: the point's System row and its
        held stars have it, and its Point source row has its method."""
        seen = source_id(200.0, -20.0, 1)
        stars = {seen: (200.0, -20.0 + 0.3 / 3600, 12.0, 0.5, 1.0)}
        rows = [
            fortin(
                Main_ID="Seen",
                Gaia_ID=seen,
                RAdeg=200.0,
                DEdeg=-20.0,
                Compact="BH",
                Other_Distance=8.0,
                Other_Distance_flag=0,
            )
        ]
        root = tmp_path / "registry"
        self.ingest(root, stars, rows)
        registry = Registry(root)
        (star,) = registry.lookup("gaia", "dr3", [str(seen)]).tolist()
        system = table(registry, SYSTEM.slug).to_pylist()
        mine = [row for row in system if star in (row["id"], row["parent"])]
        assert [row["distance"] for row in mine] == pytest.approx([8000.0] * 3)
        (point,) = table(registry, POINT_SOURCE.slug).to_pylist()
        assert (point["distance"], point["distance_method"]) == (8000.0, "estimate")

    def test_the_counterparts(self, tmp_path):
        _, counts = self.registry(tmp_path)
        assert counts[f"{FORTIN_LMXB}: seen by Gaia"] == 1
        assert counts[f"{FORTIN_LMXB}: not seen by Gaia"] == 2

    def test_the_tables(self, tmp_path):
        registry, _ = self.registry(tmp_path)
        binary = table(registry, X_RAY_BINARY.slug)
        assert len(binary) == 3
        system = table(registry, SYSTEM.slug).to_pylist()
        roots = [row for row in system if row["primary"] is None and row["depth"] == 0]
        assert sorted((r["ra"], r["dec"]) for r in roots) == [
            (100.0, 10.0),
            (150.0, 5.0),
        ]
        unseen = {row["id"] for row in roots}
        assert unseen <= set(binary["id"].to_pylist())
        point = set(table(registry, POINT_SOURCE.slug)["id"].to_pylist())
        assert not unseen & point
        held = [row for row in system if row["parent"] in unseen]
        assert len(held) == 2
        meta = {r["id"]: r for r in table(registry, METADATA.slug).to_pylist()}
        assert {meta[i]["name"] for i in unseen} == {"Neighbour", "Lost digit"}
        assert {meta[i]["class"] for i in unseen} == {"X-ray binary"}
        assert {meta[row["id"]]["class"] for row in held} == {"star", "black hole"}
        seen = set(binary["id"].to_pylist()) - unseen
        assert len(seen) == 1 and seen <= point


class TestPointDistance:
    """The System row of a point that is an X-ray binary, and its held stars,
    are at the distance that places its Point source row."""

    @staticmethod
    def distances(
        tmp_path,
        parallax: float,
        distance: float,
        error: float,
        score: float = 1.0,
        **values,
    ) -> tuple[float, float | None, list[float | None]]:
        """An ingest of one black-hole binary on a Gaia star with `parallax`
        ± 0.1 mas and quality `score` (`gaia_rows`), whose catalogue distance
        is `distance` ± `error` kpc, and Fortin's other `values`: the place of
        its Point source row, and the System `distance` of its point and of
        the stars that the point holds."""
        star = source_id(200.0, -20.0, 1)
        row = fortin(
            Main_ID="Seen",
            Gaia_ID=star,
            RAdeg=200.0,
            DEdeg=-20.0,
            Compact="BH",
            Other_Distance=distance,
            Other_Distance_err=error,
            Other_Distance_flag=0,
            **values,
        )
        root = tmp_path / "registry"
        TestIngest.ingest(root, {star: (200.0, -20.0, 12.0, parallax, score)}, [row])
        registry = Registry(root)
        (point,) = table(registry, X_RAY_BINARY.slug)["id"].to_pylist()
        rows = table(registry, POINT_SOURCE.slug)
        rows = rows.filter(pc.equal(rows["id"], point))
        rows = rows.append_column("orbit_parallax", pa.nulls(1, pa.float32()))
        rows = rows.append_column("orbit_parallax_error", pa.nulls(1, pa.float32()))
        place = star_distance(rows, placement(rows))[0][0]
        system = table(registry, SYSTEM.slug).to_pylist()
        (node,) = [r["distance"] for r in system if r["id"] == point]
        held = [r["distance"] for r in system if r["parent"] == point]
        return place, node, held

    def test_the_catalogue_distance_alone(self, tmp_path):
        place, node, held = self.distances(tmp_path, 0.2, 2.49, 0.3)
        assert place == 2490.0
        assert [node, *held] == [2490.0] * 3

    def test_a_precise_catalogue_distance_stays_below_the_parallax(self, tmp_path):
        place, node, held = self.distances(tmp_path, 0.67, 1.06, 0.01)
        assert place == pytest.approx(1000 / 0.67)
        assert [node, *held] == [place] * 3

    @pytest.mark.parametrize(("error", "radio"), [(0.2, True), (0.4, False)])
    def test_a_radio_parallax_and_the_parallax_compete_on_precision(
        self, tmp_path, monkeypatch, error, radio
    ):
        """The parallax is 0.67 ± 0.1 mas (15%). A radio parallax of 10%
        wins, one of 20% loses."""
        paper = Distance("p", Value(2.0, error), DistanceMethod.RADIO_PARALLAX)
        monkeypatch.setitem(compact_masses.DISTANCES, (*LMXB_CATALOGUE, "Seen"), paper)
        place, node, held = self.distances(tmp_path, 0.67, 1.06, 0.01)
        assert place == pytest.approx(2000.0 if radio else 1000 / 0.67)
        assert [node, *held] == [place] * 3

    @pytest.mark.parametrize(
        ("parallax", "member"),
        [(0.6, True), (0.79, True), (0.81, False), (2.0, False), (0.3, True)],
    )
    def test_a_cluster_holds_a_point_whose_parallax_agrees(
        self, tmp_path, monkeypatch, parallax, member
    ):
        """The cluster's mean parallax is 0.5 ± 0.01 mas, the point's error
        0.1 mas: they agree within 3σ up to 0.8 mas. A point that agrees
        takes the cluster's distance. One that does not is a star of the
        field, at its parallax. A point under 5σ (0.3 mas) keeps the
        cluster."""
        monkeypatch.setattr(xrb, "mean_parallaxes", lambda: {"ngc 1": (0.5, 0.01)})
        place, node, held = self.distances(
            tmp_path,
            parallax,
            2.0,
            0.05,
            Other_Distance_ref="2021MNRAS.505.5957B",
            Globular_cluster="NGC 1",
        )
        assert place == pytest.approx(2000.0 if member else 1000 / parallax)
        assert [node, *held] == pytest.approx([place] * 3)

    def test_a_flagged_parallax_does_not_test_the_cluster(self, tmp_path, monkeypatch):
        """The point's DR4 row fails the cut against spurious stars, so its
        parallax places nothing, and the cluster's distance stays."""
        monkeypatch.setattr(xrb, "mean_parallaxes", lambda: {"ngc 1": (0.5, 0.01)})
        place, node, held = self.distances(
            tmp_path,
            2.0,
            2.0,
            0.05,
            score=0.0,
            Other_Distance_ref="2021MNRAS.505.5957B",
            Globular_cluster="NGC 1",
        )
        assert place == pytest.approx(2000.0)
        assert [node, *held] == pytest.approx([place] * 3)

    def test_a_parallax_better_than_the_catalogue_distance(self, tmp_path):
        place, node, held = self.distances(tmp_path, 5.0, 0.25, 0.05)
        assert place == pytest.approx(200.0)
        assert [node, *held] == [place] * 3

    def test_the_lookup_of_the_point_leaves_the_counts_and_claims(
        self, tmp_path, monkeypatch
    ):
        rows_of = systems_ingest.RunResolver._xray_rows
        calls = []

        def spy(self, keys):
            before = Counter(self.counts), len(self._found)
            found = rows_of(self, keys)
            calls.append((bool(found), before == (self.counts, len(self._found))))
            return found

        monkeypatch.setattr(systems_ingest.RunResolver, "_xray_rows", spy)
        self.distances(tmp_path, 0.2, 2.49, 0.3)
        assert any(found for found, _ in calls)
        assert all(same for _, same in calls)

    @pytest.mark.parametrize(
        ("parallax", "distance", "error", "with_facts", "counts"),
        [
            (0.2, 2.49, 0.3, True, (0, 0)),
            (0.2, 2.49, 0.3, False, (1, 0)),
            (0.67, 1.06, 0.1, False, (0, 1)),
        ],
    )
    def test_the_summary_counts_a_point_that_is_elsewhere(
        self, tmp_path, monkeypatch, parallax, distance, error, with_facts, counts
    ):
        """Without the catalogue distance in the facts, the System row has
        no distance, or the distance of the parallax. A radio parallax places
        the last point."""
        if counts[1]:
            paper = Distance("p", Value(distance, error), DistanceMethod.RADIO_PARALLAX)
            key = (*LMXB_CATALOGUE, "Seen")
            monkeypatch.setitem(compact_masses.DISTANCES, key, paper)
        if not with_facts:
            monkeypatch.setattr(
                systems_ingest.RunResolver, "_xray_rows", lambda self, keys: {}
            )
        self.distances(tmp_path, parallax, distance, error)
        summary = stars.summary(Registry(tmp_path / "registry"), [], 0)
        assert f"Point source row with a place: {counts[0]}\n" in summary
        assert f"places its Point source row: {counts[1]}\n" in summary


def _orbit(**values) -> dict | None:
    """The drawn orbit of a low-mass binary that Gaia does not see, from a
    Fortin row with `values`. Its name has no paper."""
    row = fortin(Main_ID="XRB TEST-1", **({"Compact": "BH"} | values))
    found = xrb.read_xray_binaries(
        papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
    )
    held = {"XRB TEST-1": found.rows[0]}
    systems = build(Inputs(xray=held), FakeResolver({}, []))
    orbits = drawn.draw(systems, Inputs(xray=held), FakeResolver({}, [])).orbits
    return orbits.to_pylist()[0] if orbits.num_rows else None


class TestOrbit:
    """The orbit of a resolved binary's compact object about its donor, in
    the plane of its disk."""

    def test_kepler_gives_the_axis(self):
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        years = 9.74 / 24 / 365.25
        assert orbit["semi_major_axis"] == pytest.approx((9.33 * years**2) ** (1 / 3))
        assert orbit["barycentre"] == pytest.approx(8.9 / 9.33)
        assert orbit["period_source"] == "fortin-lmxb"
        assert orbit["semi_major_axis_source"] == "fortin-lmxb"
        assert orbit["computed"] == ["semi_major_axis"]

    def test_the_orbit_cites_the_papers_of_its_elements(self, monkeypatch):
        key = (*LMXB_CATALOGUE, "XRB TEST-1")
        ephemeris = TestEphemeris.ephemeris(Event.DONOR_IN_FRONT, 1e-8)
        monkeypatch.setitem(xrb.EPHEMERIDES, key, ephemeris)
        monkeypatch.setitem(
            xrb.INCLINATIONS, key, Inclination("tilt", Value(69.0, 0.7))
        )
        paper = Measurement("masses", mass=Value(7.0, 0.6), donor=Value(3.6, 0.6))
        monkeypatch.setitem(xrb.MEASUREMENTS, key, (paper,))
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        assert [item["reference"] for item in orbit["references"]] == [
            "torres_2019",
            "masses",
            "tilt",
        ]

    def test_a_catalogue_mass_cites_its_paper(self):
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74, Mx_ref="2003ApJ...588..452H")
        assert orbit is not None
        assert orbit["references"] == [
            {"source": "fortin-lmxb", "reference": "2003ApJ...588..452H"}
        ]

    def test_an_assumed_mass_cites_no_paper(self, monkeypatch):
        key = (*LMXB_CATALOGUE, "XRB TEST-1")
        monkeypatch.setitem(xrb.MEASUREMENTS, key, (Measurement("limit", low=3.1),))
        row = fortin(Main_ID="XRB TEST-1", Compact="BH", Period=9.74)
        (binary,) = xrb.read_xray_binaries(
            papers=[], lmxb=[row], hmxb=[], watchdog=[], blackcat=[]
        ).rows
        typical = elements.Typical({}, {}, {binary.compact.kind: 8.0})
        found = elements.xray_elements(binary, 0, typical)
        assert found is not None
        assert found.mass2 == 8.0 and found.references == ()

    @pytest.mark.parametrize("has_axis", [True, False])
    def test_xray_fallback_preserves_orbit_source_coherence(
        self, monkeypatch, has_axis
    ):
        def literature(drawer):
            number = next(iter(drawer.pairs))
            drawer._add(
                number,
                elements.Elements(
                    source=drawn.LITERATURE,
                    row=0,
                    references=(),
                    period=5.0,
                    a_au=0.1 if has_axis else None,
                    a_arcsec=None,
                    eccentricity=0.1,
                    inclination=75.0,
                    node=30.0,
                    node_ascending=True,
                    arg_periastron=22.0,
                    omega_fixed=True,
                    epoch=2458550.0,
                    mean_anomaly=0.0,
                    phase=elements.PERIASTRON,
                ),
                False,
            )

        monkeypatch.setattr(drawn.Drawer, "match_catalogues", literature)
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        if has_axis:
            assert (
                orbit["period_source"]
                == orbit["semi_major_axis_source"]
                == "literature"
            )
            assert orbit["semi_major_axis"] == 0.1
            assert orbit["mass_ratio_source"] is None
        else:
            assert (
                orbit["period_source"]
                == orbit["semi_major_axis_source"]
                == "fortin-lmxb"
            )
            assert orbit["epoch_source"] is None
            assert orbit["period"] == pytest.approx(9.74 / 24)

    @staticmethod
    def with_velocities(monkeypatch, catalogue_e: float | None = 0.26, **values):
        """The orbit of a donor of 15 M☉ and a neutron star of 1.4 M☉, with a
        velocity orbit of their pair, as the MSC's of γ Cas."""
        item = elements.Elements(
            source="msc", row=0, references=("velocities",), period=203.59,
            a_au=None, a_arcsec=None, eccentricity=0.26, inclination=None,
            node=None, node_ascending=False, arg_periastron=203.0,
            omega_fixed=True, epoch=2450576.0, mean_anomaly=0.0,
            phase=elements.PERIASTRON, k1=7.0,
        )._replace(**values)  # fmt: skip # the elements side by side

        def match(drawer):
            drawer._add(next(iter(drawer.pairs)), item, False)

        monkeypatch.setattr(drawn.Drawer, "match_catalogues", match)
        orbit = _orbit(
            Compact="NS", Mx=1.4, Mo=15.0, Period=203.371 * 24, Eccentricity=catalogue_e
        )
        assert orbit is not None
        return orbit

    def test_a_velocity_orbit_takes_the_plane_and_the_masses(self, monkeypatch):
        orbit = self.with_velocities(monkeypatch)
        names = ("period", "eccentricity", "arg_periastron", "epoch")
        assert [orbit[name] for name in names] == [203.59, 0.26, 203.0, 2450576.0]
        assert {orbit[f"{name}_source"] for name in names} == {"msc"}
        assert (orbit["inclination"], orbit["inclination_source"]) == (
            60.0,
            "fortin-lmxb",
        )
        years = 203.59 / 365.25
        assert orbit["semi_major_axis"] == pytest.approx((16.4 * years**2) ** (1 / 3))
        assert orbit["barycentre"] == pytest.approx(1.4 / 16.4)
        assert orbit["assumed"] == ["inclination", "node"]
        assert orbit["references"] == [{"source": "msc", "reference": "velocities"}]

    def test_the_velocities_of_the_compact_object_turn_the_orbit(self, monkeypatch):
        """K1 of the neutron star is about 10 times that of the donor."""
        orbit = self.with_velocities(monkeypatch, k1=75.0)
        assert orbit["arg_periastron"] == 23.0

    @pytest.mark.parametrize(
        "values",
        [
            {"period": 150.0},
            {"eccentricity": 0.5},
            {"epoch": None, "mean_anomaly": None, "phase": None},
            {"assumed": frozenset({"arg_periastron"})},
            {"catalogue_e": None},
        ],
    )
    def test_another_or_a_partial_solution_leaves_the_model(self, monkeypatch, values):
        orbit = self.with_velocities(monkeypatch, **values)
        assert orbit["period_source"] == orbit["arg_periastron_source"] == "fortin-lmxb"
        assert orbit["period"] == pytest.approx(203.371)
        assert "epoch" in orbit["assumed"]

    @pytest.mark.parametrize("kind", [Kind.ORBIT, Kind.JET])
    def test_a_jet_is_a_proxy_for_the_orbital_node(self, monkeypatch, kind):
        key = (*LMXB_CATALOGUE, "XRB TEST-1")
        monkeypatch.setattr(xrb, "AXES", {key: Axis((), kind, 42.0, 1.0)})
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        assert orbit["node"] == 312
        assert ("node" in orbit["assumed"]) == (kind == Kind.JET)

    def test_the_plane_is_the_disks_assumed_one(self):
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        assert (orbit["eccentricity"], orbit["inclination"], orbit["node"]) == (
            0.0,
            60.0,
            90.0,
        )
        assert orbit["node_ascending"]
        assert orbit["assumed"] == [
            "arg_periastron",
            "eccentricity",
            "epoch",
            "inclination",
            "node",
        ]

    def test_a_low_mass_donor_with_no_mass_fills_its_lobe(self):
        orbit = _orbit(Mx=8.9, Period=5.0)
        assert orbit is not None
        assert orbit["barycentre"] == pytest.approx(8.9 / (8.9 + 0.55))
        assert "masses" in orbit["assumed"]

    def test_an_eccentric_orbit_takes_an_assumed_omega(self):
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74, Eccentricity=0.3)
        assert orbit is not None
        assert (orbit["eccentricity"], orbit["arg_periastron"]) == (
            pytest.approx(0.3),
            90.0,
        )
        assert "eccentricity" not in orbit["assumed"]
        assert "arg_periastron" in orbit["assumed"]

    def test_a_neutron_star_with_no_mass_has_the_pulsars(self):
        orbit = _orbit(Compact="NS", Bursts="yes", Mo=0.43, Period=9.74)
        assert orbit is not None
        assert orbit["barycentre"] == pytest.approx(1.35 / 1.78)
        assert "masses" in orbit["assumed"]

    @pytest.mark.parametrize(
        "values", [{"Mx": 8.9, "Mo": 0.43}, {"Mo": 0.43, "Period": 9.74}]
    )
    def test_no_period_or_no_hole_mass_no_orbit(self, values):
        assert _orbit(**values) is None


class TestTypical:
    """A binary that lacks a period or a mass takes the catalogue's median."""

    @staticmethod
    def binaries(*rows: dict) -> list:
        found = xrb.read_xray_binaries(
            papers=[],
            lmxb=[
                fortin(Main_ID=f"XRB TEST-{n}", **({"Compact": "BH"} | row))
                for n, row in enumerate(rows)
            ],
            hmxb=[],
            watchdog=[],
            blackcat=[],
        )
        return found.rows

    def test_the_medians_of_measured_values(self):
        found = self.binaries(
            {"Mx": 6.0, "Mo": 0.4, "Period": 6.0},
            {"Mx": 8.0, "Mo": 0.6, "Period": 12.0},
            {"Mx": 30.0, "Period": 96.0, "Period_flag": 2},
        )
        typical = elements.typical_xray(found)
        assert typical.period == pytest.approx({"low-mass": 0.375, None: 0.375})
        assert typical.donor == pytest.approx({"low-mass": 0.5, None: 0.5})
        assert typical.compact == pytest.approx({"black hole": 8.0})

    def test_a_binary_with_no_period_takes_the_typical_one(self):
        *others, lone = self.binaries(
            {"Mx": 6.0, "Mo": 0.4, "Period": 6.0},
            {"Mx": 8.0, "Mo": 0.6, "Period": 12.0},
            {},
        )
        item = elements.xray_elements(lone, 0, elements.typical_xray(others))
        assert item is not None
        assert item.period == pytest.approx(0.375)
        assert {"period", drawn.ASSUMED_MASSES} <= item.assumed
        assert (item.mass1, item.mass2) == pytest.approx((0.99, 7.0))

    def test_no_typical_value_no_orbit(self):
        (lone,) = self.binaries({})
        assert elements.xray_elements(lone, 0, elements.Typical({}, {}, {})) is None


class TestEphemeris:
    """A published ephemeris places the pair along its orbit while its errors
    still fix the phase."""

    KEY = ("fortin-lmxb", "2024", "XRB TEST-1")

    @staticmethod
    def ephemeris(event: Event, period_error: float) -> Ephemeris:
        return Ephemeris(
            "torres_2019",
            Value(2458540.043, 0.002),
            "HJD",
            event,
            Value(0.4, period_error),
        )

    @staticmethod
    def use(monkeypatch, table: dict) -> None:
        """Read `table` for the binary's period and for its phase."""
        monkeypatch.setattr(xrb, "EPHEMERIDES", table)
        monkeypatch.setattr(elements, "EPHEMERIDES", table)

    def test_the_table_cites_its_papers(self):
        papers = {**compact_masses.REFERENCES, **xray_ephemerides.REFERENCES}
        assert {e.reference for e in xray_ephemerides.EPHEMERIDES.values()} <= set(
            papers
        )
        assert elements.phase_known(xray_ephemerides.EPHEMERIDES[_lmxb("1A 0620-00")])
        assert not elements.phase_known(
            xray_ephemerides.EPHEMERIDES[_lmxb("V* IL Lup")]
        )
        assert not elements.phase_known(
            xray_ephemerides.EPHEMERIDES[_lmxb("V* KV UMa")]
        )

    @pytest.mark.parametrize(
        ("event", "anomaly"),
        [(Event.DONOR_IN_FRONT, 0.0), (Event.DONOR_RECEDING, 90.0)],
    )
    def test_the_donor_in_front_at_the_epoch(self, monkeypatch, event, anomaly):
        self.use(monkeypatch, {self.KEY: self.ephemeris(event, 1e-8)})
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        assert (orbit["period"], orbit["epoch"], orbit["phase"]) == (
            0.4,
            2458540.043,
            "conjunction",
        )
        assert orbit["mean_anomaly"] == pytest.approx(anomaly)
        assert "epoch" not in orbit["assumed"]
        assert orbit["references"] == [
            {"source": "fortin-lmxb", "reference": "torres_2019"}
        ]

    def test_a_lost_phase_keeps_the_papers_period(self, monkeypatch):
        self.use(monkeypatch, {self.KEY: self.ephemeris(Event.DONOR_IN_FRONT, 1e-4)})
        orbit = _orbit(Mx=8.9, Mo=0.43, Period=9.74)
        assert orbit is not None
        assert "epoch" in orbit["assumed"]
        assert orbit["period"] == 0.4
        assert orbit["references"] == [
            {"source": "fortin-lmxb", "reference": "torres_2019"}
        ]

    def test_a_lost_phase_still_supplies_a_missing_period(self, monkeypatch):
        self.use(monkeypatch, {self.KEY: self.ephemeris(Event.DONOR_IN_FRONT, 1e-4)})
        orbit = _orbit(Mx=8.9, Mo=0.43)
        assert orbit is not None
        assert "epoch" in orbit["assumed"]
        assert "period" not in orbit["assumed"]
        assert orbit["period"] == 0.4


class TestPaperBinaries:
    """The binaries of other galaxies that papers resolve: each under its
    galaxy by PGC number, with no distance until the commit gives it its
    galaxy's. A disputed mass makes a candidate, and a dispute leaves no
    mass."""

    @staticmethod
    def found() -> dict[str, xrb.XrayBinary]:
        binaries = xrb.read_xray_binaries(
            lmxb=[], hmxb=[], watchdog=[], blackcat=[], parallaxes={}
        )
        return {item.name: item for item in binaries.rows}

    def test_the_table(self):
        found = self.found()
        assert set(found) == {item.name for item in xray_papers.BINARIES}
        m33 = found["M33 X-7"]
        assert (m33.compact.kind, m33.compact.status) == ("black hole", "confirmed")
        assert m33.facts["compact_mass_reference"] == "ramachandran_2022"
        assert (m33.compact_mass, m33.donor_mass) == (11.4, 38.0)
        assert m33.facts["compact_mass_lower"] == pytest.approx(9.7)
        assert m33.facts["inclination"] == 65.0
        assert m33.facts["orbital_period_reference"] == "pietsch_2006"
        assert m33.facts["kind"] == "high-mass"
        assert m33.facts["donor_spectral_type"] == "O9 II"
        # M101 ULX-1: a lower limit confirms the black hole and gives no mass.
        m101 = found["M101 ULX-1"]
        assert (m101.compact.status, m101.compact_mass) == ("confirmed", None)
        assert m101.facts["compact_mass_lower"] == 4.6
        assert m101.facts["orbital_period"] == 8.24
        assert m101.facts["orbital_period_reference"] == "liu_2013"
        # NGC 7793 P13 pulses.
        p13 = found["NGC 7793 P13"]
        assert p13.compact.kind == "neutron star"
        assert (p13.facts["spin_period"], p13.facts["spin_period_error"]) == (
            0.4183891,
            1e-7,
        )
        assert p13.facts["spin_period_reference"] == {
            "source": "xrb-papers",
            "reference": "israel_2017",
        }
        assert p13.facts["orbital_period"] == 63.9

    def test_disputes(self):
        found = self.found()
        ic10 = found["IC 10 X-1"]
        assert (ic10.compact.kind, ic10.compact.status) == ("black hole", "candidate")
        assert ic10.compact_mass is None
        assert "compact_mass_lower" not in ic10.facts
        # The newest paper's mass stands after the dispute, a candidate's.
        ngc300 = found["NGC 300 X-1"]
        assert ngc300.compact.status == "candidate"
        assert ngc300.compact_mass == 17.0
        assert ngc300.facts["compact_mass_reference"] == "binder_2021"

    def test_no_distance_and_the_galaxy_parent(self):
        found = self.found()
        for item in found.values():
            assert (item.distance, item.distance_method) == (None, None)
            assert item.cloud is None
            assert item.facts["distance_catalogue"] is None
        parents = xrb.galaxy_parents(xrb.XrayBinaries(list(found.values()), Counter()))
        (links,) = [p.links.to_pylist() for p in parents]
        by_child = {r["child"]["catalogue_id"]: r for r in links}
        assert by_child["M33 X-7"] == {
            "child": {
                "catalogue": "xrb-papers",
                "release": "2026",
                "catalogue_id": "M33 X-7",
            },
            "parent": {"catalogue": "pgc", "release": "leda", "catalogue_id": "5818"},
        }
        assert len(by_child) == len(found)

    def test_every_paper_is_cited(self):
        keys = {
            key
            for item in self.found().values()
            for key in (
                item.facts.get("compact_mass_reference"),
                item.facts.get("orbital_period_reference"),
                item.facts.get("inclination_reference"),
                (item.facts["distance_reference"] or {}).get("reference"),
                (item.facts["spin_period_reference"] or {}).get("reference"),
                *(e["reference"] for e in item.compact.evidence),
            )
            if key
        }
        papers = compact_masses.REFERENCES | xray_ephemerides.REFERENCES
        assert keys <= set(papers)


def node_list() -> SimbadList:
    """SIMBAD's IC 10 X-1: a node of the donor and three neighbours within 1″,
    with no Gaia id, beside a Galactic node that no binary names."""
    arcsec = 1 / 3600
    objects = [
        (130456, "[BWF97] IC 10 X-1", "HXB", 0.0, 0.0, ["NAME IC 10 X-1"]),
        (131411, "[MAC92] 17-A", "WR*", 0.3, 0.5, []),
        (131412, "[MAC92] 17-B", "*", -0.4, 0.1, []),
        (131402, "[CC2004] J002029.0+591651.6", "*", -0.2, 0.2, []),
        (131403, "[CC2004] J002029.1+591651.7", "*", 0.5, 0.2, []),
        (7, "Other node", "**", 40.0, 0.0, []),
        (8, "Other A", "*", 40.0, 0.5, []),
    ]
    return SimbadList(
        {
            oid: SimbadObject(
                oid,
                main,
                IC10_X1[0] + east * arcsec / np.cos(np.radians(IC10_X1[1])),
                IC10_X1[1] + north * arcsec,
                identifiers=names,
                row={"otype": otype},
            )
            for oid, main, otype, east, north, names in objects
        },
        {130456: [131411, 131412, 131402, 131403], 7: [8]},
        {},
        frozenset(),
        frozenset(),
        frozenset({"HXB", "WR*", "*", "**"}),
    )


IC10_X1 = (5.12121, 59.28110)


def ic10_binary(name: str = "IC 10 X-1", **moved) -> xrb.XrayBinaries:
    ra, dec = moved.get("ra", IC10_X1[0]), moved.get("dec", IC10_X1[1])
    paper = xray_papers.PaperBinary(name, ra, dec, 1305, "BH", "WNE")
    return xrb.read_xray_binaries(
        papers=[xrb.paper_row(paper)], lmxb=[], hmxb=[], watchdog=[], blackcat=[]
    )


class TestSimbadNodes:
    """A binary that SIMBAD lists as a node of several stars takes the node.
    The donor that DONORS names is its point. The other stars are no members
    of it, and a binary of the papers gives them its galaxy. SIMBAD's trees
    drop the node, so it makes no second object."""

    @staticmethod
    def rows(stars: SimbadList) -> dict[str, tuple[float, float]]:
        """Every object but a node is a SIMBAD row of the run."""
        return {
            str(oid): (item.ra, item.dec)
            for oid, item in stars.objects.items()
            if oid not in stars.children
            and item.ra is not None
            and item.dec is not None
        }

    def test_the_named_donor_is_the_point(self):
        stars = node_list()
        found = xrb.simbad_counterparts(
            ic10_binary(), stars, self.rows(stars), unpositioned
        )
        (item,) = found.rows
        assert (item.simbad, item.node) == (131411, 130456)
        assert item.neighbours == (131402, 131403, 131412)
        assert found.counts[f"{XRB_PAPERS}: SIMBAD objects, the donor of a node"] == 1
        (row,) = xrb.engine_rows(found, XRB_PAPERS, frozenset()).to_pylist()
        assert row["claims"] == [
            {"catalogue": "simbad", "release": "oid", "catalogue_id": "131411"}
        ]
        parents = xrb.galaxy_parents(found)
        (stars_of,) = [p for p in parents if p.name == f"{XRB_PAPERS} node stars"]
        assert stars_of.links.to_pylist() == [
            {
                "child": {"catalogue": "simbad", "release": "oid", "catalogue_id": i},
                "parent": {
                    "catalogue": "pgc",
                    "release": "leda",
                    "catalogue_id": "1305",
                },
            }
            for i in ("131402", "131403", "131412")
        ]

    def test_by_position_with_no_named_donor(self):
        """A binary of another name 0.4″ from the node takes it. With no donor
        named, it is a root that claims the node."""
        stars = node_list()
        arcsec = 1 / 3600
        found = xrb.simbad_counterparts(
            ic10_binary("Unnamed", dec=IC10_X1[1] + 0.4 * arcsec),
            stars,
            self.rows(stars),
            unpositioned,
        )
        (item,) = found.rows
        assert (item.simbad, item.node, item.point) == (0, 130456, False)
        assert len(item.neighbours) == 4
        assert found.counts[f"{XRB_PAPERS}: SIMBAD nodes with no named donor"] == 1
        systems = catalogue.catalogue_systems(empty_systems(), found.rows)
        (ids,) = systems.nodes["catalogue_ids"].to_pylist()
        assert {
            "catalogue": "simbad",
            "release": "oid",
            "catalogue_id": "130456",
        } in ids

    def test_a_far_node_or_a_donor_that_is_no_row(self):
        stars = node_list()
        rows = self.rows(stars)
        far = ic10_binary("Far", dec=IC10_X1[1] + 0.1)
        assert xrb.simbad_counterparts(far, stars, rows, unpositioned).rows[0].node == 0
        del rows["131411"]
        (item,) = xrb.simbad_counterparts(ic10_binary(), stars, rows, unpositioned).rows
        assert (item.simbad, item.node) == (0, 130456)

    def test_the_trees_drop_a_taken_node(self):
        stars = node_list()
        trees = simbad_trees.read_simbad(stars)
        assert (trees.num_rows, set(trees["system"].to_pylist())) == (
            7,
            {"130456", "7"},
        )
        trees = simbad_trees.read_simbad(stars, frozenset({130456}))
        assert (trees.num_rows, set(trees["system"].to_pylist())) == (2, {"7"})


def empty_systems() -> assemble.Systems:
    empty = pa.table({})
    return assemble.Systems(
        nodes=assemble.NODES.empty_table(),
        members=assemble.MEMBERS.empty_table(),
        points=empty,
        absorbed=empty,
        distances=empty,
        hosts=empty,
        overlaps=empty,
        names=assemble.NAMES.empty_table(),
        events=empty,
        counts=Counter(),
    )


class TestGalaxyDistance:
    """A binary with no distance of its own takes its galaxy's adopted
    distance at the commit, with the method `galaxy`, and so do the System
    rows of its system. A paper's distance stays. A binary whose galaxy the
    run lacks has none."""

    def test_the_commit(self, tmp_path, monkeypatch):
        own = (*PAPERS_CATALOGUE, "Measured")
        monkeypatch.setitem(
            compact_masses.DISTANCES, own, Distance("liu_2013", Value(7000.0, 100.0))
        )
        monkeypatch.setattr(xrb, "DISTANCES", compact_masses.DISTANCES)
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        write_gz(
            hecate_dir / "hecate.dat.gz",
            [hecate_line(*M101, 241.0), hecate_line(*OTHER, 1200.0)],
        )
        papers = [
            xray_papers.PaperBinary("In M101", *M101_ULX1, M101[0], "BH", "WN8"),
            xray_papers.PaperBinary(
                "Measured", OTHER[1], OTHER[2], OTHER[0], "NS", "B"
            ),
            xray_papers.PaperBinary("Lost", 300.0, -40.0, LOST, "BH", "O"),
        ]
        found = xrb.read_xray_binaries(
            papers=[xrb.paper_row(p) for p in papers],
            lmxb=[],
            hmxb=[],
            watchdog=[],
            blackcat=[],
        )
        prepared = galaxy_ingest.prepare(
            (Hecate(hecate_dir),), [], lambda families, names: idents(), galaxies={}
        )
        root = tmp_path / "registry"
        with IngestRun.start(root, root / "backup") as run:
            pairs, held = xrb.system_pairs(found)
            inputs = Inputs(
                orbits=pairs,
                orbit_dr4_ids=np.zeros(pairs.num_rows, np.int64),
                xray=held,
            )
            added = systems_ingest.add_systems(run, inputs, None, True)
            rows = xrb.engine_rows(found, XRB_PAPERS, frozenset())
            run.add(xrb.SOURCES[XRB_PAPERS], [rows])
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(
                run, True, prepared, added, xrb.galaxy_parents(found)
            )
            tree.flow = lambda: NO_FLOW
            run.commit()
        registry = Registry(root)
        meta = {r["id"]: r for r in table(registry, METADATA.slug).to_pylist()}
        galaxy = {r["id"]: r for r in table(registry, REDSHIFT.slug).to_pylist()}
        binary = {
            meta[r["id"]]["name"]: r
            for r in table(registry, X_RAY_BINARY.slug).to_pylist()
        }
        system = table(registry, SYSTEM.slug).to_pylist()
        m101 = binary["In M101"]
        host = galaxy[meta[m101["id"]]["parent"]]
        assert m101["adopted_distance"] == host["adopted_distance"] > 0
        assert m101["adopted_method"] == "galaxy"
        assert m101["distance_catalogue"] is None
        nodes = [r for r in system if r["root"] == m101["id"]]
        assert len(nodes) == 3
        assert {r["distance"] for r in nodes} == {host["adopted_distance"]}
        (top,) = [r for r in nodes if r["id"] == m101["id"]]
        assert (top["distance_method"], top["distance_sources"]) == (
            "galaxy",
            [XRB_PAPERS],
        )
        measured = binary["Measured"]
        assert measured["adopted_distance"] is None
        assert measured["distance_catalogue"] == "literature"
        (top,) = [r for r in system if r["id"] == measured["id"]]
        assert top["distance"] == 7_000_000.0
        lost = binary["Lost"]
        assert lost["adopted_distance"] is None
        (top,) = [r for r in system if r["id"] == lost["id"]]
        assert top["distance"] is None

    def test_a_point_takes_it_as_its_distance_group(self):
        """`placement.read_region` fills the distance group of a binary's
        point that has none, as a pulsar's from its timing."""
        point = pa.table(
            {
                "id": pa.array([1, 2, 3], pa.int64()),
                **{
                    name: pa.array([None, 5.0, None], pa.float32())
                    for name in ("distance", "distance_lower", "distance_upper")
                },
                "distance_method": pa.array([None, "parallax", None], pa.string()),
                "distance_source": pa.array([None, "gaia", None], pa.string()),
            }
        )
        binaries = pa.table(
            {
                "id": pa.array([1, 2, 3], pa.int64()),
                "adopted_distance": [852_500.0, 900_000.0, 769_000.0],
                "adopted_distance_error": [15_700.0, 1.0, None],
                "adopted_method": ["galaxy"] * 3,
                "x_ray_binary_source": [XRB_PAPERS] * 3,
            }
        )
        rows = with_distance_group(point, xray_distances(binaries)).to_pylist()
        assert rows[0] == {
            "id": 1,
            "distance": 852_500.0,
            "distance_lower": 836_800.0,
            "distance_upper": 868_200.0,
            "distance_method": "galaxy",
            "distance_source": XRB_PAPERS,
        }
        assert rows[1]["distance"] == 5.0
        # A distance with no error has no bounds.
        assert rows[2]["distance"] == 769_000.0
        assert rows[2]["distance_lower"] is None
        assert rows[2]["distance_upper"] is None


def test_every_catalogue_ranks_its_distance():
    assert sorted(xrb.PREFERENCE) == sorted(xrb.CATALOGUES)


def test_a_node_is_of_a_node_class_or_an_x_ray_binary_with_a_system_row():
    classes = pa.array(
        ["binary star", "multiple star", "X-ray binary", "X-ray binary", "star", None]
    )
    system = 1 << SYSTEM_TABLE
    masks = pa.array([system, system, system | 1 << 8, 1 << 8, system, system])
    assert assemble.is_node(classes, masks.cast(pa.uint32())).tolist() == [
        True,
        True,
        True,
        False,
        False,
        False,
    ]


@pytest.fixture(autouse=True)
def cloud_surfaces(monkeypatch):
    from tests.extrasolar.test_magellanic import stubs

    monkeypatch.setattr(
        "space_map_data.extrasolar.sources.magellanic.compact_surfaces", stubs
    )
