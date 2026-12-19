"""Tests for the pulsar passes: ATNF, McGill and GPPS."""

import json
import math
import re
import shutil
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pytest
from astropy.io import fits

from space_map_data.download.providers.stars import gaia_source
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.swap import ExportRefused
from space_map_data.extrasolar import families, sky
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.pulsars import atnf, catalogues, distance
from space_map_data.extrasolar.pulsars.atnf import Pulsar
from space_map_data.extrasolar.pulsars.catalogues import GppsPulsar
from space_map_data.extrasolar.pulsars.counterparts import counterparts
from space_map_data.extrasolar.pulsars.distance import Measured, place
from space_map_data.extrasolar.pulsars.ingest import (
    ATNF,
    GPPS,
    MCGILL,
    PULSAR,
    Catalogues,
    Inputs,
    Record,
    _atnf_measured,
    _ecliptic,
    _gpps_records,
    _loose_periods,
    _position,
    add_pulsars,
    build_records,
    place_parents,
    same_pulsar,
    spin_down,
)
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import simbad
from space_map_data.extrasolar.sources.distances import CLOUDS
from space_map_data.extrasolar.sources.gaia import GAIA_DR4
from space_map_data.extrasolar.sources.simbad import SIMBAD, SimbadList
from space_map_data.extrasolar.tables import (
    METADATA,
    PULSAR_TABLE,
    PULSAR_TIMING,
    TABLES,
)
from tests.extrasolar.conftest import id_of, offset, table_rows
from tests.extrasolar.test_class_sources import write_psrcat
from tests.extrasolar.test_neutron_stars import cooling_line, cooling_page, numbers
from tests.extrasolar.test_simbad import star, write_simbad
from tests.extrasolar.test_stars import DEC, RA


def hms(ra: float) -> str:
    hours = ra / 15
    h, rest = int(hours), (hours - int(hours)) * 60
    return f"{h:02d}:{int(rest):02d}:{(rest - int(rest)) * 60:09.6f}"


def dms(dec: float) -> str:
    sign, dec = ("-" if dec < 0 else "+"), abs(dec)
    d, rest = int(dec), (dec - int(dec)) * 60
    return f"{sign}{d:02d}:{int(rest):02d}:{(rest - int(rest)) * 60:08.5f}"


def entry(psrj: str, at: tuple[float, float], *lines: str) -> str:
    ra, dec = at
    return "\n".join(
        [
            f"PSRJ     {psrj}                    ref",
            f"RAJ      {hms(ra)}           1    ref",
            f"DECJ     {dms(dec)}            1    ref",
            *lines,
            "@-----------------------------------------------------------------",
        ]
    )


class TestAtnfValues:
    """Values, errors and references as psrcat.db writes them."""

    PULSAR = atnf.parse_pulsars(
        """\
PSRJ     J0002+6216                    cwp+17
RAJ      00:02:58.17              2    cwp+17
DECJ     +62:16:09.4              1    cwp+17
F0       8.66824782740            10   cwp+17
F1       -4.48354E-13             5    cwp+17
PX       0.6                      5    bst+23
DIST_DM  6.357                         ymw17
POSEPOCH 51544.5                       cwp+17
TYPE     HE[wcp+18],AXP(?)
ASSOC    GRS:4FGL_J0002.8+6217[aab+22],GC:NGC104
@---
"""
    )[0]

    def test_an_error_counts_in_the_last_digit(self):
        assert self.PULSAR.error("RAJ") == pytest.approx(0.02)
        assert self.PULSAR.error("DECJ") == pytest.approx(0.1)
        assert self.PULSAR.error("F1") == pytest.approx(5e-18)
        assert self.PULSAR.error("DIST_DM") is None
        assert self.PULSAR.reference("DIST_DM") == "ymw17"
        assert self.PULSAR.reference("PX") == "bst+23"

    def test_the_period_from_the_frequency(self):
        period, error = self.PULSAR.period
        assert period == pytest.approx(1 / 8.66824782740)
        assert error == pytest.approx(1e-10 / 8.66824782740**2)
        derivative, _ = self.PULSAR.period_derivative
        assert derivative == pytest.approx(4.48354e-13 / 8.66824782740**2)

    def test_codes_and_associations(self):
        assert self.PULSAR.codes == {"HE"}
        assert self.PULSAR.associations == ["GRS:4FGL_J0002.8+6217", "GC:NGC104"]
        assert self.PULSAR.epoch("POSEPOCH") == 2000.0

    def test_sexagesimal(self):
        assert atnf.sexagesimal("-01:30") == -1.5
        assert atnf.sexagesimal("+00:00:36") == pytest.approx(0.01)

    def test_a_sexagesimal_error_counts_in_its_last_written_field(self):
        # J0032+6946's DECJ error is 18 arcmin.
        (pulsar,) = atnf.parse_pulsars(
            "PSRJ     J0032+6946\n"
            "RAJ      00:32                    3\n"
            "DECJ     +69:43                   18\n"
            "@---\n"
        )
        found = _position(pulsar)
        assert found["dec_error"] == pytest.approx(18 * 60 * 1000)
        cos_dec = math.cos(math.radians(atnf.sexagesimal("+69:43")))
        assert found["ra_error"] == pytest.approx(3 * 60 * 15 * cos_dec * 1000)
        assert self.PULSAR.sexagesimal_error("RAJ") == pytest.approx(0.02)

    def test_a_zero_ecliptic_value_is_a_value(self):
        (pulsar,) = atnf.parse_pulsars(
            "PSRJ     J0000+0000\nELONG    10.0\nELAT     0.0\n"
            "PMELONG  0.0\nPMELAT   1.0\n@---\n"
        )
        (found,) = _ecliptic([pulsar])
        assert np.isfinite(np.array([found["ra"], found["dec"]], float)).all()
        assert found["pmra"] is not None

    def test_spin_down(self):
        # The Crab: P 33 ms, Ṗ 4.2e-13.
        found = spin_down(0.0337, 4.2e-13)
        assert found["age"] == pytest.approx(1271, rel=0.01)
        assert found["b_surface"] == pytest.approx(3.8e12, rel=0.01)
        assert found["edot"] == pytest.approx(4.3e38, rel=0.02)
        assert spin_down(1.0, -1e-15) == {}


class TestPlace:
    """The best kind of distance first, then the smallest relative error; the
    bounds and YMW16 at low accuracy."""

    VLBI = Measured(0.5, 0.1, 0.1, distance.PARALLAX, distance.VLBI, "cornell")

    def test_a_parallax_under_the_cut_is_none(self):
        assert distance.from_parallax(2.0, 0.5, distance.TIMING, "atnf") is None
        found = distance.from_parallax(2.0, 0.1, distance.TIMING, "atnf")
        assert found is not None
        assert (found.distance, found.method) == (0.5, distance.PARALLAX)

    @pytest.mark.parametrize(
        ("method", "rank"),
        [
            ("VLBI (VLBA)", distance.VLBI),
            ("VLBI (VLBA) + Timing", distance.VLBI_TIMING),
            ("Timing", distance.TIMING),
            ("Optical (HST)", distance.OPTICAL),
            ("Gaia DR3", distance.OPTICAL),
            ("Pbdot, GR, Gal potn.", distance.OWN),
        ],
    )
    def test_the_ranks_of_the_list(self, method, rank):
        assert distance.list_rank(method) == rank

    def test_a_list_distance_that_is_no_parallax(self):
        found = distance.from_parallax(1.0, 0.01, distance.OWN, "cornell")
        assert found is not None
        assert found.method == distance.INDEPENDENT

    def test_a_better_kind_wins_over_a_smaller_error(self):
        timing = Measured(0.6, 0.01, 0.01, distance.PARALLAX, distance.TIMING, "a")
        paper = Measured(0.7, 0.001, 0.001, distance.INDEPENDENT, distance.OWN, "a")
        found = place([paper, timing, self.VLBI], "atnf-psrcat", ymw16=1.0)
        assert (found.distance, found.catalogue) == (500.0, "cornell")
        assert place([paper, timing], "atnf-psrcat").distance == 600.0

    def test_in_a_rank_the_smallest_relative_error_wins(self):
        near = Measured(0.2, 0.05, 0.05, distance.PARALLAX, distance.VLBI, "near")
        bare = Measured(0.4, None, None, distance.PARALLAX, distance.VLBI, "bare")
        found = place([bare, near, self.VLBI], "atnf-psrcat")
        assert (found.distance, found.lower, found.upper) == pytest.approx(
            (500.0, 400.0, 600.0)
        )
        assert place([bare], "atnf-psrcat").distance == 400.0

    def test_a_cluster_wins(self):
        cluster = Measured(
            4.5, 0.03, 0.03, distance.CLUSTER, distance.CLUSTER_MEMBER, "b", "NGC_104"
        )
        found = place([self.VLBI, cluster], "atnf-psrcat")
        assert (found.distance, found.reference) == (4500.0, "NGC_104")

    @pytest.mark.parametrize(
        ("bounds", "placed"),
        [((2.0, 2.5), 2250.0), ((1.0, 3.0), None), ((2.0, None), None)],
    )
    def test_bounds(self, bounds, placed):
        found = place([], "atnf-psrcat", bounds=bounds, ymw16=1.0)
        assert found.method == distance.BOUNDS
        assert found.distance == placed
        assert found.lower == bounds[0] * 1000

    def test_ymw16_and_its_edge(self):
        found = place([], "atnf-psrcat", ymw16=3.0)
        assert (found.distance, found.method) == (3000.0, distance.YMW16)
        assert place([], "atnf-psrcat", ymw16=25.0).distance is None

    def test_a_cloud_member_is_at_the_cloud(self):
        smc = CLOUDS[0]
        cloud = distance.in_cloud(smc, smc.ra, smc.dec)
        found = place([cloud], "atnf-psrcat", bounds=(56.2, 63.5), ymw16=4.0)
        assert (found.distance, found.lower, found.upper) == pytest.approx(
            (61250.0, 60750.0, 61750.0)
        )
        assert (found.method, found.catalogue, found.reference) == (
            "surface",
            "magellanic-clouds",
            "graczyk_2020",
        )
        # A paper's distance of the object itself comes before its Cloud's.
        own = Measured(60.0, 3.0, 3.0, distance.INDEPENDENT, distance.OWN, "a")
        assert place([cloud, own], "atnf-psrcat").distance == 60000.0


@pytest.mark.parametrize(
    ("parallax", "reference", "placed"),
    [
        ("dgb+19", "dgb+19", 3300.0),
        ("dgb+19", "other", 1000 / 0.3),
        ("", "", 1000 / 0.3),
    ],
)
def test_a_distance_from_the_paper_of_the_parallax_stands_for_it(
    parallax, reference, placed
):
    """Deller et al. 2019 give J1741-0840 a distance from their own parallax.
    Two values with no reference are of no known paper."""
    pulsar = atnf.parse_pulsars(
        entry(
            "J1741-0840",
            ALONE,
            f"PX       0.30                     5    {parallax}",
            f"DIST_A   3.3                      8    {reference}",
        )
    )[0]
    found = place(_atnf_measured(pulsar, [], None, {}), "atnf-psrcat")
    assert found.distance == pytest.approx(placed)


def test_the_place_parents():
    """A Cloud member under its galaxy, a cluster member under the cluster of
    the Baumgardt pass."""
    records = [
        Record(ATNF, "J0100-7211", "PSR J0100-7211", PULSAR, {}, cloud="SMC"),
        Record(ATNF, "J1000+1000", "PSR J1000+1000", PULSAR, {}),
        Record(ATNF, "J1748-2446A", "PSR J1748-2446A", PULSAR, {}, cluster="Ter_5"),
        Record(MCGILL, "SGR 0526-66", "SGR 0526-66", "magnetar", {}, cloud="LMC"),
    ]
    found = {
        given.name: [
            (
                link["child"]["catalogue"],
                link["child"]["catalogue_id"],
                link["parent"]["catalogue"],
                link["parent"]["release"],
                link["parent"]["catalogue_id"],
            )
            for link in given.links.to_pylist()
        ]
        for given in place_parents(records)
    }
    assert found == {
        "atnf-psrcat Magellanic Clouds": [("atnf", "J0100-7211", "lvdb", "key", "smc")],
        "atnf-psrcat globular clusters": [
            ("atnf", "J1748-2446A", "baumgardt", "4", "Ter_5")
        ],
        "mcgill-magnetars Magellanic Clouds": [
            ("mcgill", "SGR 0526-66", "lvdb", "key", "lmc")
        ],
    }


class TestSamePulsar:
    """Position, and a period that agrees, else a DM that agrees where a
    period is unknown."""

    RA_, DEC_ = np.array([10.0, 10.0]), np.array([0.0, 0.02])
    PERIOD, DM = np.array([1.0, 0.5]), np.array([100.0, np.nan])

    def match(self, *found):
        return same_pulsar(self.RA_, self.DEC_, self.PERIOD, self.DM, found)

    def test_the_nearest_match(self):
        assert self.match(10, 0, 1.0005, 102) == 0

    def test_a_harmonic_without_a_dm(self):
        assert self.match(10, 0.02, 1.0, 50) == 1

    def test_a_revised_dm(self):
        """GPPS revised J1958+3156's DM from 401.2 to 378.9."""
        assert self.match(10, 0, 1.0, 120) == 0

    def test_a_frequency_for_the_period(self):
        """GPPS gives J1935+2200 a period of 1.096485 s, the inverse of ATNF's
        0.9120059 s, at the same position and DM."""
        found = (10, 0, 1.096485, 293.9)
        assert same_pulsar(*self.one(0.9120059, 293.68), found) == 0

    def test_a_period_that_one_lacks(self):
        """GPPS's J1844-0142g, of ATNF's J1843-0147_P with no period."""
        assert same_pulsar(*self.one(np.nan, 531.0), (10, 0, 0.007828, 531.0)) == 0
        assert same_pulsar(*self.one(0.7, 154.0), (10, 0, None, 154.0)) == 0
        assert same_pulsar(*self.one(0.7, 154.0), (10, 0, None, 170.0)) is None
        assert same_pulsar(*self.one(np.nan, np.nan), (10, 0, 0.5, 154.0)) is None

    @pytest.mark.parametrize(
        "found",
        [
            (10, 0, 1.01, 100),
            (10, 0.1, 1.0, 100),
            (10, 0, None, None),
        ],
    )
    def test_no_match(self, found):
        assert same_pulsar(*self.one(1.0, 100.0), found) is None

    def test_two_periods_that_disagree_are_two_pulsars(self):
        assert same_pulsar(*self.one(0.405454, 73.0), (10, 0, 0.358389, 73.2)) is None

    def test_a_loose_period_leaves_the_dm_to_decide(self):
        """GPPS's J1752-1258g, 62″ from ATNF's J1753-12, an RRAT of the same
        DM whose P rests on 3 single pulses."""
        loose = np.array([True])
        found = (10, 0, 0.358389, 73.2)
        assert same_pulsar(*self.one(0.405454, 73.0), found, loose=loose) == 0
        found = (10, 0, 0.358389, 90.0)
        assert same_pulsar(*self.one(0.405454, 73.0), found, loose=loose) is None

    def test_the_loose_periods(self):
        """An RRAT's P is loose until a timing gives its Ṗ."""

        def row(kind: str | None, derivative: float | None) -> Record:
            entry = Pulsar("J1753-12", type=kind)
            columns = {"period": 0.405454, "period_derivative": derivative}
            return Record(
                ATNF, "J1753-12", "PSR J1753-12", PULSAR, columns, entry=entry
            )

        rows = [row("RRAT", None), row("RRAT", 1e-15), row(None, None)]
        assert _loose_periods(rows).tolist() == [True, False, False]

    def test_a_gpps_period_replaces_a_loose_one(self):
        """The merged J1753-12 takes GPPS's timed 0.358 s, not the 0.405 s of
        its 3 single pulses, by position or by J name."""

        def rrat(name: str, ra: float) -> Record:
            columns: dict[str, object] = {
                "ra": ra,
                "dec": 0.0,
                "period": 0.405454,
                "period_error": 1e-6,
                "dm": 73.0,
            }
            entry = Pulsar(name, type="RRAT")
            return Record(ATNF, name, f"PSR {name}", PULSAR, columns, entry=entry)

        by_position, by_name = rrat("J1753-12", 10.0), rrat("J1900-01", 50.0)
        gpps = [
            GppsPulsar("gpps0811", "J1752-1258g", 10.0, 0.0, 0.358389, 73.2),
            GppsPulsar("gpps0900", "J1900-01g", 50.2, 0.0, 0.358389, 90.0),
        ]
        found = Catalogues(
            [], {}, [], gpps, {}, [], [], frozenset(), frozenset(), [], []
        )
        records = _gpps_records(found, [by_position, by_name], Counter())
        for record, twin in zip(records, (by_position, by_name), strict=True):
            assert (ATNF.catalogue, ATNF.release, twin.catalogue_id) in record.claims
            assert twin.columns["period"] is None
            assert twin.columns["period_error"] is None
            assert record.columns["period"] == 0.358389

    @pytest.mark.parametrize("other_period", [1.642508, None])
    def test_a_loose_period_tells_a_twin_of_two_namesakes(self, other_period):
        """Only the timing match can claim an ATNF row shared by namesakes."""
        columns: dict[str, object] = {
            "ra": 292.37,
            "dec": 13.62,
            "period": 0.20332,
            "dm": 282.4,
        }
        atnf = Record(
            ATNF,
            "J1929+1337_P",
            "PSR J1929+1337_P",
            PULSAR,
            columns,
            entry=Pulsar("J1929+1337_P", type="RRAT"),
        )
        gpps = [
            GppsPulsar("gpps0472", "J1929+1337g", 292.42, 13.62, other_period, 282.4),
            GppsPulsar("gpps0495", "J1929+1337g", 292.37, 13.62, 0.203318, 282.4),
        ]
        found = Catalogues(
            [], {}, [], gpps, {}, [], [], frozenset(), frozenset(), [], []
        )
        other, twin = _gpps_records(found, [atnf], Counter())
        claim = (ATNF.catalogue, ATNF.release, "J1929+1337_P")
        assert claim not in other.claims and other.others == ["J1929+1337_P"]
        assert claim in twin.claims and not twin.others

    @staticmethod
    def one(
        period: float, dm: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """The arrays of one pulsar at (10, 0)."""
        return np.array([10.0]), np.array([0.0]), np.array([period]), np.array([dm])


class FakeRun:
    """Objects at positions, with the pass rows that hold them."""

    def __init__(self, objects: list[tuple[int, float, float]], rows: dict[str, list]):
        self.table = pa.table(
            {
                "key": [k for k, _, _ in objects],
                "ra": [ra for _, ra, _ in objects],
                "dec": [dec for _, _, dec in objects],
            }
        )
        self.rows = rows

    def objects(self, region: int) -> pa.Table:
        cells = sky.cells(self.table["ra"].to_numpy(), self.table["dec"].to_numpy())
        return self.table.filter(pa.array(sky.region_of(cells) == region))

    def pass_rows(self, keys, columns):
        return {
            name: pa.Table.from_pylist(rows) for name, rows in self.rows.items() if rows
        }


def gaia_row(key: int, source_id: str) -> dict:
    return {"key": key, "catalogue_id": source_id}


def simbad_row(key: int, oid: str, otype: str, error: float = 0.5) -> dict:
    return {
        "key": key,
        "catalogue_id": oid,
        "simbad_otype": otype,
        "match_error": error,
    }


class TestCounterparts:
    """A neutron-star row of SIMBAD first, else one Gaia star."""

    def search(self, run, arcsec=0.0, error=0.1, known=False, moving=True):
        ra, dec = offset(RA, DEC, arcsec, 0)
        return counterparts(
            run,
            np.array([ra]),
            np.array([dec]),
            np.array([error]),
            np.array([known]),
            np.array([moving]),
            frozenset(),
        )[0]

    @staticmethod
    def cluster(named: frozenset[str], *arcsec: float) -> list:
        """Pulsars `arcsec` east of a pulsar's SIMBAD row, as in a globular
        cluster."""
        run = FakeRun([(6, RA, DEC)], {SIMBAD.name: [simbad_row(6, "3750980", "Psr")]})
        ra, dec = zip(*(offset(RA, DEC, a, 90) for a in arcsec))
        n = len(arcsec)
        return counterparts(
            run,
            np.array(ra),
            np.array(dec),
            np.full(n, 0.1),
            np.zeros(n, bool),
            np.zeros(n, bool),
            named,
        )

    def test_a_row_that_names_give_another_pulsar_is_not_found(self):
        assert self.cluster(frozenset(), 0.2) == [("simbad", "oid", "3750980")]
        assert self.cluster(frozenset({"3750980"}), 0.2) == [None]

    def test_a_row_that_two_pulsars_find_is_neithers(self):
        assert self.cluster(frozenset(), 0.0, 0.2) == [None, None]

    def test_one_gaia_star(self):
        run = FakeRun([(5, RA, DEC)], {GAIA_DR4.name: [gaia_row(5, "77")]})
        assert self.search(run, 0.2) == ("gaia", "dr4", "77")
        assert self.search(run, 0.5) is None

    def test_two_gaia_stars_are_none(self):
        near = offset(RA, DEC, 0.1, 90)
        run = FakeRun(
            [(5, RA, DEC), (6, *near)],
            {GAIA_DR4.name: [gaia_row(5, "77"), gaia_row(6, "78")]},
        )
        assert self.search(run) is None

    def test_a_neutron_star_row_comes_first(self):
        near = offset(RA, DEC, 0.5, 90)
        run = FakeRun(
            [(5, RA, DEC), (6, *near)],
            {
                GAIA_DR4.name: [gaia_row(5, "77")],
                SIMBAD.name: [simbad_row(6, "980711", "N*")],
            },
        )
        assert self.search(run) == ("simbad", "oid", "980711")
        # A pulsar with its own SIMBAD row looks for Gaia only.
        assert self.search(run, known=True) == ("gaia", "dr4", "77")

    def test_a_star_of_simbad_is_no_pulsar(self):
        run = FakeRun([(6, RA, DEC)], {SIMBAD.name: [simbad_row(6, "9", "*")]})
        assert self.search(run) is None

    def test_gaia_needs_a_proper_motion(self):
        run = FakeRun([(5, RA, DEC)], {GAIA_DR4.name: [gaia_row(5, "77")]})
        assert self.search(run, moving=False) is None

    def test_a_crowded_field_gives_none(self):
        # 11 stars within 15″ put 11 × (0.9″ / 15″)² chance stars in the circle
        # of an error of 0.3″, and 11 × (0.067″ / 15″)² for an error of 0.01″.
        around = [(10 + i, *offset(RA, DEC, 10.0, 36 * i)) for i in range(10)]
        run = FakeRun(
            [(5, RA, DEC), *around],
            {GAIA_DR4.name: [gaia_row(k, str(k)) for k, _, _ in [(5, 0, 0), *around]]},
        )
        assert self.search(run, error=0.3) is None
        assert self.search(run, error=0.01) == ("gaia", "dr4", "5")

    def test_a_wide_error_does_not_search(self):
        run = FakeRun([(5, RA, DEC)], {GAIA_DR4.name: [gaia_row(5, "77")]})
        assert self.search(run, error=2.0) is None
        assert self.search(run, error=np.nan) is None


def at(arcmin: float, angle: float = 0.0) -> tuple[float, float]:
    return offset(RA, DEC, arcmin * 60, angle)


# Places of the fixture pulsars, arcmin apart.
GAIA_STAR = at(0)
NEUTRON_STAR = at(10)
ALONE = at(20)
IN_CLUSTER = at(30)
EDGE = at(40)
MAGNETAR = at(50)
NEW_GPPS = at(60)
LMC_MAGNETAR = (
    15 * atnf.sexagesimal("05:26:00.89"),
    atnf.sexagesimal("-66:04:36.3"),
)
PSRCAT = "\n".join(
    [
        "#CATALOGUE 2.9.0",
        entry(
            "J0001+0001",
            GAIA_STAR,
            "PB       1.5                           ref",
            "A1       2.0                           ref",
            "ECC      0.1                           ref",
            "BINCOMP  He                            ref",
            "P0       0.003                         ref",
            "PMRA     0.0                      1    ref",
            "PMDEC    0.0                      1    ref",
            "POSEPOCH 57936.0                       ref",
            "DIST_DM  1.2                           ymw17",
        ),
        entry(
            "J0720-3125",
            NEUTRON_STAR,
            "TYPE     XINS,NRAD",
            "PX       2.8                      4    ref",
            "DIST_DM  0.5                           ymw17",
        ),
        entry(
            "J0100-7211",
            at(70),
            "ASSOC    EXGAL:SMC",
            "DIST_A   59.7                          scg+04",
            "DIST_DM  25.0  ymw17",
        ),
        entry(
            "J1000+1000",
            ALONE,
            "P0       0.5                           ref",
            "P1       1e-13                         ref",
            "DIST_A   2.0                      1    ref",
        ),
        entry("J1001+1001", IN_CLUSTER, "ASSOC    GC:TestCluster"),
        entry("J1002+1002", EDGE, "DIST_DM  25.0                          ymw17"),
        entry(
            "J1003+1003",
            MAGNETAR,
            "TYPE     AXP,NRAD",
            "P0       5.0                           ref",
        ),
        # McGill's SGR 0526-66, with no LMC association.
        entry("J0525-6607", LMC_MAGNETAR, "P0       8.0                ref"),
    ]
)


def test_the_twin_of_a_cloud_magnetar_is_in_its_cloud(tmp_path):
    """ATNF names no Cloud for J0525-6607, McGill's SGR 0526-66. Its DIST_A
    and YMW16 distance do not place either in the Galaxy."""
    twin = entry("J0525-6607", LMC_MAGNETAR, "P0       8.0                ref")
    galactic = entry(
        "J0525-6607",
        LMC_MAGNETAR,
        "P0       8.0                ref",
        "DIST_A   2.0                      1    ref",
        "DIST_DM  4.0                           ymw17",
    )
    inputs = write_inputs(tmp_path)
    psrcat = write_psrcat(tmp_path / "twin_pkg.tar.gz", PSRCAT.replace(twin, galactic))
    found = Catalogues.read(replace(inputs, psrcat=psrcat))
    listed = SimbadList.read(write_simbad(tmp_path / "simbad", []))
    records, counts = build_records(found, listed)
    by_name = {(r.source.name, r.catalogue_id): r for r in records}
    atnf_twin = by_name[(ATNF.name, "J0525-6607")]
    magnetar = by_name[(MCGILL.name, "SGR 0526-66")]
    assert atnf_twin.cloud == magnetar.cloud == "LMC"
    for record in (atnf_twin, magnetar):
        assert (record.columns["distance"], record.columns["distance_method"]) == (
            49000.0,
            "surface",
        )
    assert atnf_twin.columns["distance_ymw16"] is None
    assert counts["atnf: in the LMC, by McGill"] == 1
    links = {
        (link["child"]["catalogue_id"], link["parent"]["catalogue_id"])
        for given in place_parents(records)
        for link in given.links.to_pylist()
    }
    assert {("J0525-6607", "lmc"), ("SGR 0526-66", "lmc")} <= links


def test_a_cluster_member_hangs_under_its_cluster(tmp_path):
    """The cluster that places a member is its parent; a pulsar in no
    cluster has none."""
    found = Catalogues.read(write_inputs(tmp_path))
    listed = SimbadList.read(write_simbad(tmp_path / "simbad", []))
    records, _ = build_records(found, listed)
    clusters = {r.catalogue_id: r.cluster for r in records if r.source is ATNF}
    assert clusters["J1001+1001"] == "TestCluster"
    assert clusters["J1000+1000"] is None
    links = [
        (link["child"]["catalogue_id"], link["parent"]["catalogue_id"])
        for given in place_parents(records)
        if given.name == f"{ATNF.name} globular clusters"
        for link in given.links.to_pylist()
    ]
    assert links == [("J1001+1001", "TestCluster")]


def write_inputs(tmp_path: Path) -> Inputs:
    names = tmp_path / "names.csv"
    names.write_text("name,oid,main_id,otype\nJ0720-3125,4500628,PSR J0720-3125,Psr\n")
    mcgill = tmp_path / "TabO1.csv"
    header = (
        "Name,Period,Period_Err,Pdot_lim,Pdot,Pdot_Err,B_lim,B,Edot_lim,Edot,"
        "Age_lim,Age,Dist_lim,Dist,Dist_EUp,Dist_EDn,Ref_Dist,Assoc,Bands,"
        "RA,RA_Err,Decl,Decl_Err"
    )
    ra, dec = MAGNETAR
    mcgill.write_text(
        f"{header}\n"
        f"SGR 1003+10,5.01,0.01,,1E-11,,,2E+14,,3E+33,,8E+3,,3.6,0.4,0.4,dv06,,X,"
        f"{hms(ra).replace(':', ' ')},0.1,{dms(dec).replace(':', ' ')},0.5\n"
        f'SGR 0526-66,8.0,,,,,,,,,,,,53.6,1.2,1.2,h12,"LMC, N49",X,'
        f"05 26 00.89,0.1,-66 04 36.3,0.6\n"
        f"SGR 0755-2933 #,,,,,,,,,,,,,,,,,,X,07 55 42.48,0.15,-29 33 49.2,2.0\n"
    )
    gpps = tmp_path / "GPPSnewPSR.html"
    rows = [
        ("J1000+1000g", '<a href="p.txt">gpps0001</a>', 0.5, 30.0, ALONE),
        ("J1500+1500g", "gpps0002", 0.7, 40.0, NEW_GPPS),
    ]
    gpps.write_text(
        "".join(
            f'<tr><td align="left"><!--Name-->{name}</td>\n'
            f'<td align="left"><!--gppsNo-->{number}</td>\n'
            f'<td align="right"><!--Period-->{period}</td>\n'
            f'<td align="right"><!--DM-->{dm}</td>\n'
            f'<td align="right"><!--RA-->{hms(pos[0])[:5]}</td>\n'
            f'<td align="right"><!--DEC-->{dms(pos[1])[:6]}</td>\n'
            for name, number, period, dm, pos in rows
        )
    )
    ymw16 = tmp_path / "ymw16-distances.csv"
    ymw16.write_text(
        "number,name,dm,distance_kpc,pygedm\n"
        "gpps0001,J1000+1000g,30.0,2.5,3.3.0\n"
        "gpps0002,J1500+1500g,40.0,3.2,3.3.0\n"
    )
    parallaxes = tmp_path / "Parallaxes.txt"
    parallaxes.write_text(
        "# list\n!!psr\nJName = J1000+1000\nBName =\nPI = 0.4\neplus = +0.2\n"
        "eminus = -0.2\nRefname = Someone (2020)\nMethod  = VLBI\n"
    )
    clusters = tmp_path / "combined_table.txt"
    ra, dec = IN_CLUSTER
    clusters.write_text(
        "# header\n"
        f"TestCluster {ra:.5f} {dec:.5f} 4.52 0.03 "
        + " ".join(["1"] * 13)
        + " 50.0"
        + " 1" * 18
        + "\n"
    )
    freire = tmp_path / "GCpsr.txt"
    freire.write_text("47 Tuc (NGC 104)\n J0024-7204C  1.21  5.75\n")
    fermi = tmp_path / "3pc.fits"
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.BinTableHDU.from_columns(
                [fits.Column(name="PSRJ", format="10A", array=["J1000+1000"])]
            ),
        ]
    ).writeto(fermi)
    masses = tmp_path / "NS_masses.txt"
    masses.write_text(
        "J1000+1000\t2.000\t1.0\t1.0\t0.01\t0\t\t1.5(1)\t0.2(1)\tPSR-WD\n"
    )
    cooling = tmp_path / "cooldat.html"
    ordinary = [
        cooling_line(f"PSR J20{n}0+0000", numbers("0.1", "1e12", age, "--- 60 ---"))
        for n, age in enumerate(("1e3", "1e4", "1e5"))
    ]
    cooling.write_text(cooling_page(("Ordinary pulsars", ordinary)))
    return Inputs(
        psrcat=write_psrcat(tmp_path / "psrcat_pkg.tar.gz", PSRCAT),
        simbad_names=names,
        magnetars=mcgill,
        gpps=gpps,
        parallaxes=parallaxes,
        clusters=clusters,
        cluster_pulsars=freire,
        gamma_ray=fermi,
        gpps_ymw16=ymw16,
        masses=masses,
        cooling=cooling,
    )


class TestCatalogues:
    def test_mcgill(self, tmp_path):
        found = catalogues.read_magnetars(write_inputs(tmp_path).magnetars)
        # The candidate is left out.
        assert [m.name for m in found] == ["SGR 1003+10", "SGR 0526-66"]
        assert (found[0].cloud, found[1].cloud) == (None, "LMC")
        assert found[0].distance == 3.6
        assert found[0].ra_error == pytest.approx(
            1.5 * math.cos(math.radians(MAGNETAR[1]))
        )

    def test_a_gpps_period_of_nines_is_none(self, tmp_path):
        inputs = write_inputs(tmp_path)
        page = inputs.gpps.read_text()
        for nines in ("99.9999", "9.999999"):
            inputs.gpps.write_text(
                page.replace("<!--Period-->0.5<", f"<!--Period-->{nines}<")
            )
            first, second = catalogues.read_gpps(inputs.gpps)
            assert (first.period, second.period) == (None, 0.7)

    def test_gpps_and_parallaxes(self, tmp_path):
        inputs = write_inputs(tmp_path)
        gpps = catalogues.read_gpps(inputs.gpps)
        assert [(g.number, g.name) for g in gpps] == [
            ("gpps0001", "J1000+1000g"),
            ("gpps0002", "J1500+1500g"),
        ]
        assert gpps[1].dm == 40.0
        distances = catalogues.read_gpps_ymw16(inputs.gpps_ymw16, gpps)
        assert distances == {"gpps0001": 2.5, "gpps0002": 3.2}
        (parallax,) = catalogues.read_parallaxes(inputs.parallaxes)
        assert parallax.names == ("J1000+1000",)
        assert parallax.error == 0.2

    def test_the_list_takes_its_papers_error(self, tmp_path):
        """J1738+0333's VLBI + timing error is 0.46 in the list, 0.046 in
        Ding et al. 2023. Only the printed value is corrected."""
        path = tmp_path / "Parallaxes.txt"
        entry = "PI = {}\neplus = +{}\neminus = -{}\nRefname = D\nMethod = {}\n"
        path.write_text(
            "!!psr\nJName = J1738+0333\nBName =\n"
            + entry.format(0.589, 0.46, 0.46, "VLBI (VLBA) + Timing")
            + entry.format(0.50, 0.06, 0.06, "VLBI (VLBA)")
            + "!!psr\nJName = J1738+0333\n"
            + entry.format(0.589, 0.47, 0.47, "VLBI (VLBA) + Timing")
        )
        found = catalogues.read_parallaxes(path)
        assert [(p.parallax, p.plus, p.minus) for p in found] == [
            (0.589, 0.046, 0.046),
            (0.50, 0.06, 0.06),
            (0.589, 0.47, 0.47),
        ]

    def test_the_ymw16_distances_fail_fast(self, tmp_path):
        inputs = write_inputs(tmp_path)
        gpps = catalogues.read_gpps(inputs.gpps)
        other = replace(gpps[1], dm=41.0)
        with pytest.raises(ValueError, match="from another GPPS page"):
            catalogues.read_gpps_ymw16(inputs.gpps_ymw16, [gpps[0], other])
        inputs.gpps_ymw16.unlink()
        with pytest.raises(
            FileNotFoundError, match=re.escape(catalogues.YMW16_COMMAND)
        ):
            Catalogues.read(inputs)


def rows_of(source, values: list[dict]) -> pa.Table:
    """Pass rows with every column that `source` carries, null unless given."""
    fields = {
        column.name: column
        for table in (METADATA, *TABLES)
        for group in table.groups_of(source.name)
        for column in group.columns
    }
    names = ["catalogue_id", "mint", "match_ra", "match_dec", *fields]
    return pa.table(
        {
            name: pa.array(
                [row.get(name) for row in values],
                fields[name].type if name in fields else None,
            )
            for name in names
        }
    )


class TestIngest:
    """The passes on a registry with a Gaia star and a SIMBAD neutron star."""

    @pytest.fixture
    def inputs(self, tmp_path):
        return write_inputs(tmp_path)

    @pytest.fixture
    def root(self, tmp_path, inputs):
        root = tmp_path / "root"
        self.ingest(tmp_path, root, inputs)
        return root

    @staticmethod
    def ingest(tmp_path, root, inputs, ranges=None):
        directory = write_simbad(
            tmp_path / "simbad",
            [
                star(
                    980711,
                    *NEUTRON_STAR,
                    "RX J0720.4-3125",
                    otype="N*",
                    coo_err_maj=300,
                )
            ],
        )
        listed = SimbadList.read(directory)
        simbad_rows, _ = simbad.engine_rows(listed, listed.handed(), set(), {}, {})
        ra, dec = GAIA_STAR
        gaia_rows = rows_of(
            GAIA_DR4,
            [
                {
                    "catalogue_id": "77",
                    "mint": True,
                    "match_ra": ra,
                    "match_dec": dec,
                    "ra": ra,
                    "dec": dec,
                }
            ],
        )
        with IngestRun.start(root, tmp_path / "backup") as run:
            run.add(GAIA_DR4, [gaia_rows], ranges is None)
            run.add(SIMBAD, [simbad_rows], ranges is None)
            add_pulsars(run, listed, Catalogues.read(inputs), ranges)
            run.commit()

    def test_a_gaia_counterpart_keeps_its_home(self, root):
        pulsar = id_of(root, ATNF, "J0001+0001")
        assert pulsar == id_of(root, GAIA_DR4, "77")
        assert table_of(pulsar) == 1
        timing = table_rows(root, PULSAR_TIMING.slug)
        row = timing.filter(pc.equal(timing["id"], pulsar)).to_pylist()[0]
        assert row["binary_period"] == 1.5
        assert row["companion_type"] == "He"
        assert row["distance_method"] == distance.YMW16
        meta = table_rows(root, METADATA.slug)
        found = meta.filter(pc.equal(meta["id"], pulsar)).to_pylist()[0]
        assert found["class"] == "binary pulsar"
        assert found["mask"] & (1 << PULSAR_TABLE)

    def test_a_neutron_star_of_simbad_is_the_pulsar(self, root):
        pulsar = id_of(root, ATNF, "J0720-3125")
        assert pulsar == id_of(root, SIMBAD, 980711)
        timing = table_rows(root, PULSAR_TIMING.slug)
        row = timing.filter(pc.equal(timing["id"], pulsar)).to_pylist()[0]
        assert row["distance_method"] == distance.PARALLAX
        assert row["radio"] is False
        assert row["x_ray"] is True

    def test_a_lone_pulsar_mints_in_pulsar_timing(self, root):
        timing = table_rows(root, PULSAR_TIMING.slug)
        by_name = {row["pulsar_name"]: row for row in timing.to_pylist()}
        alone = by_name["J1000+1000"]
        assert table_of(alone["id"]) == PULSAR_TABLE
        # The VLBI parallax is under the cut, so ATNF's distance places it.
        assert (alone["distance"], alone["distance_method"]) == (2000.0, "independent")
        assert alone["gamma_ray"] is True
        assert (alone["mass"], alone["mass_reference"]["source"]) == (
            1.5,
            "freire-ns-masses",
        )
        # t_c 8·10⁴ yr: the fixture's fit gives 60 eV at any age.
        assert alone["surface_temperature_basis"] == "age"
        assert alone["surface_temperature"] == pytest.approx(60 * 11604.518)
        cluster = by_name["J1001+1001"]
        assert (cluster["distance"], cluster["distance_method"]) == (4520.0, "cluster")
        # The YMW16 edge places nothing, and the pulsar still has its ID.
        edge = by_name["J1002+1002"]
        assert edge["distance"] is None
        assert edge["distance_ymw16"] == 25000.0
        # At the SMC's distance, not ATNF's older one or YMW16's edge, which
        # is no fact of a Cloud member.
        smc = by_name["J0100-7211"]
        assert (smc["distance"], smc["distance_method"]) == (61250.0, "surface")
        assert smc["distance_ymw16"] is None

    def test_mcgill_joins_its_atnf_pulsar(self, root):
        magnetar = id_of(root, ATNF, "J1003+1003")
        assert magnetar == id_of(root, MCGILL, "SGR 1003+10")
        # ATNF lists no LMC association, McGill does.
        lmc = id_of(root, MCGILL, "SGR 0526-66")
        assert lmc == id_of(root, ATNF, "J0525-6607") != 0
        meta = table_rows(root, METADATA.slug)
        found = meta.filter(pc.equal(meta["id"], magnetar)).to_pylist()[0]
        assert (found["name"], found["class"]) == ("SGR 1003+10", "magnetar")
        timing = table_rows(root, PULSAR_TIMING.slug)
        row = timing.filter(pc.equal(timing["id"], magnetar)).to_pylist()[0]
        assert row["distance_catalogue"] == "mcgill-magnetars"
        assert row["distance"] == 3600.0
        # McGill's emission flags come first, so the J name hides no SGR.
        assert row["pulsar_name"] == "J1003+1003"
        assert row["soft_gamma_repeater"] is True
        # McGill measures its 53.6 kpc to the LMC: the LMC's distance replaces it.
        row = timing.filter(pc.equal(timing["id"], lmc)).to_pylist()[0]
        assert (row["distance"], row["distance_method"]) == (49000.0, "surface")

    def test_gpps_adds_what_atnf_lacks(self, root):
        assert id_of(root, GPPS, "gpps0001") == id_of(root, ATNF, "J1000+1000")
        new = id_of(root, GPPS, "gpps0002")
        assert table_of(new) == PULSAR_TABLE
        timing = table_rows(root, PULSAR_TIMING.slug)
        row = timing.filter(pc.equal(timing["id"], new)).to_pylist()[0]
        assert row["distance_method"] == distance.YMW16
        assert row["distance_catalogue"] == "fast-gpps"
        assert row["distance"] == row["distance_ymw16"] == pytest.approx(3200.0)
        # The survey number is the key, the J name the name.
        assert row["pulsar_name"] == "J1500+1500g"
        meta = table_rows(root, METADATA.slug)
        found = meta.filter(pc.equal(meta["id"], new)).to_pylist()[0]
        assert found["name"] == "PSR J1500+1500g"

    def test_a_gpps_id_stays_when_atnf_lists_it(self, tmp_path, root, inputs):
        new = id_of(root, GPPS, "gpps0002")
        later = (
            PSRCAT
            + "\n"
            + entry(
                "J1500+1500", NEW_GPPS, "P0       0.7                           ref"
            )
        )
        listed = replace(
            inputs, psrcat=write_psrcat(tmp_path / "later_pkg.tar.gz", later)
        )
        self.ingest(tmp_path, root, listed)
        assert id_of(root, ATNF, "J1500+1500") == new
        assert id_of(root, GPPS, "gpps0002") == new

    def test_a_name_of_another_period_is_no_twin(self, tmp_path, root, inputs):
        """GPPS gives J1000+1000g to a pulsar of another period. Its id then
        keeps no ID of ATNF's J1000+1000, which an ingest gave it."""
        twin = id_of(root, ATNF, "J1000+1000")
        assert id_of(root, GPPS, "gpps0001") == twin
        page = inputs.gpps.read_text()
        other = tmp_path / "other.html"
        other.write_text(page.replace("<!--Period-->0.5<", "<!--Period-->0.9<"))
        self.ingest(tmp_path, root, replace(inputs, gpps=other))
        assert id_of(root, ATNF, "J1000+1000") == twin
        assert id_of(root, GPPS, "gpps0001") not in (0, twin)

    def test_a_namesake_takes_the_twin_that_another_left(self, tmp_path, inputs):
        """GPPS names two pulsars J1000+1000g (J1929+1337g). When their periods
        swap, the twin's GPPS row links its id elsewhere, which deletes its
        link on the twin, so the other namesake joins the twin at the next
        ingest. The export after the deleting ingest passes its checks when
        the served export is older than the deletion or has no `deletes`
        mark, and refuses the loss when it is as new."""
        page = inputs.gpps.read_text()
        ra, dec = ALONE
        namesake = (
            '<tr><td align="left"><!--Name-->J1000+1000g</td>\n'
            '<td align="left"><!--gppsNo-->gpps0003</td>\n'
            '<td align="right"><!--Period-->{}</td>\n'
            '<td align="right"><!--DM-->30.0</td>\n'
            f'<td align="right"><!--RA-->{hms(ra + 0.05)[:5]}</td>\n'
            f'<td align="right"><!--DEC-->{dms(dec)[:6]}</td>\n'
        )
        ymw16 = tmp_path / "ymw16-namesake.csv"
        ymw16.write_text(
            inputs.gpps_ymw16.read_text() + "gpps0003,J1000+1000g,30.0,2.5,3.3.0\n"
        )
        first, swapped = tmp_path / "first.html", tmp_path / "swapped.html"
        first.write_text(page + namesake.format(0.9))
        swapped.write_text(
            page.replace("<!--Period-->0.5<", "<!--Period-->0.9<")
            + namesake.format(0.5)
        )
        root = tmp_path / "namesakes"
        self.ingest(tmp_path, root, replace(inputs, gpps=first, gpps_ymw16=ymw16))
        twin = id_of(root, ATNF, "J1000+1000")
        assert id_of(root, GPPS, "gpps0001") == twin
        assert id_of(root, GPPS, "gpps0003") not in (0, twin)
        served = tmp_path / "served"
        export_extrasolar(root, served, workers=1)
        later = replace(inputs, gpps=swapped, gpps_ymw16=ymw16)
        self.ingest(tmp_path, root, later)
        moved = id_of(root, GPPS, "gpps0001")
        assert moved not in (0, twin)
        assert self._cross_ids(root, twin) == {"J1000+1000"}
        assert "gpps0001" in self._cross_ids(root, moved)

        def export(ingest: int | None) -> None:
            """Export over a copy of the served export, marked as built at
            `ingest`, or unmarked when None."""
            out = tmp_path / f"out-{ingest}"
            shutil.copytree(served, out)
            path = out / "v1" / "x" / "metadata.json"
            metadata = json.loads(path.read_text())
            assert metadata["registry"]["deletes"] is True
            if ingest is None:
                del metadata["registry"]["deletes"]
            else:
                metadata["registry"]["ingest"] = ingest
            path.write_text(json.dumps(metadata))
            export_extrasolar(root, out, workers=1)

        with pytest.raises(ExportRefused, match="served ID lost catalogue ids"):
            export(Registry(root).last_ingest)
        export(Registry(root).last_ingest - 1)
        export(None)
        self.ingest(tmp_path, root, later)
        assert id_of(root, GPPS, "gpps0003") == twin
        assert id_of(root, GPPS, "gpps0001") == moved
        assert self._cross_ids(root, twin) == {"J1000+1000", "gpps0003"}

    @staticmethod
    def _cross_ids(root, id_):
        meta = table_rows(root, "metadata").filter(pc.equal(pc.field("id"), id_))
        return {x["catalogue_id"] for x in meta["cross_ids"][0].as_py()}

    def test_a_partial_ingest_keeps_the_pulsars_in_its_ranges(self, tmp_path, inputs):
        ra, dec = np.array([ALONE[0]]), np.array([ALONE[1]])
        pixel = int(sky.cells(ra, dec, gaia_source.PIXEL_LEVEL)[0])
        root = tmp_path / "partial"
        self.ingest(tmp_path, root, inputs, [(pixel, pixel + 1)])
        assert id_of(root, ATNF, "J1000+1000")
        assert id_of(root, ATNF, "J1002+1002") == 0

    def test_a_pulsar_without_a_star_row_has_its_class_families(self, tmp_path, root):
        export_extrasolar(root, tmp_path / "out", workers=1)
        reader = ExportReader(tmp_path / "out" / "v1" / "x")
        column, neutron_star = families.column_bit("neutron-star")
        for name, family in (("J1000+1000", "pulsar"), ("J1003+1003", "magnetar")):
            found = reader.lookup(str(id_of(root, ATNF, name)))
            assert found is not None and set(found.rows) == {PULSAR_TIMING.slug}
            mask = found.metadata[column]
            assert mask & families.column_bit(family)[1] and mask & neutron_star
        counts = {e["slug"]: e for e in reader.metadata[column]}
        # SGR 1003+10 and SGR 0526-66 of the LMC.
        assert counts["magnetar"]["published"] == 2


@pytest.fixture(autouse=True)
def cloud_surfaces(monkeypatch):
    from tests.extrasolar.test_magellanic import stubs

    monkeypatch.setattr(
        "space_map_data.extrasolar.sources.magellanic.compact_surfaces", stubs
    )
