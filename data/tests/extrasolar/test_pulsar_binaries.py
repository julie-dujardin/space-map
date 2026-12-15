"""Tests for the binary pulsars that the star systems hold: which are
resolved, which an X-ray binary holds, the pulsar and its companion inside
the point of the pulsar's ATNF row, and the timing distance of that point."""

from collections import Counter
from dataclasses import replace

import pyarrow as pa
import pyarrow.compute as pc
import pytest

from space_map_data.extrasolar.pulsars.atnf import Pulsar
from space_map_data.extrasolar.pulsars.binaries import (
    BinaryPulsar,
    binary_pulsars,
    companion_class,
    pulsar_pairs,
)
from space_map_data.extrasolar.pulsars.ingest import (
    ATNF,
    BINARY_PULSAR,
    GPPS,
    PULSAR,
    Record,
)
from space_map_data.extrasolar.sources import xray_binaries as xrb
from space_map_data.extrasolar.systems import drawn
from space_map_data.extrasolar.systems.build import build
from space_map_data.extrasolar.systems.ingest import FACT_POINT, held_names
from space_map_data.extrasolar.systems.prepare import Inputs
from space_map_data.extrasolar.systems.registry import point_facts
from space_map_data.extrasolar.systems.resolve import PARALLAX
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    FORTIN_HMXB,
    FORTIN_LMXB,
    merge_by_source_order,
)
from tests.extrasolar.systems_fakes import FakeResolver, fact
from tests.extrasolar.test_systems_elements import J0437
from tests.extrasolar.test_xray_binaries import fortin


def record(psrj: str, companion: str | None, **values) -> Record:
    """An ATNF row of a binary pulsar at (10°, 20°)."""
    columns = {
        "ra": 10.0,
        "dec": 20.0,
        "companion_type": companion,
        "binary_period": 1.5,
        "eccentricity": 0.1,
        "companion_mass": 0.2,
    } | values
    return Record(ATNF, psrj, f"PSR {psrj}", BINARY_PULSAR, columns)


class TestCompanion:
    """A companion is resolved only by a certain BINCOMP code that all its
    references share."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("He[why+25]", "white dwarf"),
            ("CO[dpr+10]", "white dwarf"),
            ("He[rfg+22],He[tvs+26]", "white dwarf"),
            ("NS[bdp+03]", "neutron star"),
            ("MS[jml+94]", "star"),
            ("UL[fck+03]", None),
            ("HeT[rsa+14]", None),
            ("He(?)[mgf+19]", None),
            ("MS[a],He[b]", None),
            (None, None),
        ],
    )
    def test_the_codes(self, text, expected):
        assert companion_class(text) == expected


class TestResolved:
    """An ATNF binary pulsar with a certain companion is resolved, unless an
    X-ray binary is that pulsar."""

    def test_the_resolved_ones(self):
        records = [
            record("J0001+0001", "He[a]"),
            record("J0002+0002", "UL[a]"),
            replace(record("J0003+0003", None), cls=PULSAR),
            Record(GPPS, "1", "PSR J0004+0004", PULSAR, {}),
        ]
        (found,) = binary_pulsars(records, [])
        assert found == BinaryPulsar(
            "J0001+0001", "PSR J0001+0001", "white dwarf", 1.5, 0.1, 0.2
        )

    def test_the_timing_orbit(self):
        """The ATNF entry of a pulsar with an inclination and a mass gives
        its timing orbit; one with neither gives none."""
        entry = Pulsar(
            "J0437-4715", values={k: (v, None, "r") for k, v in J0437.items()}
        )
        timed = replace(record("J0437-4715", "He[a]"), entry=entry)
        bare = replace(timed, catalogue_id="J0002+0002", entry=Pulsar("J0002+0002"))
        with_orbit, without = binary_pulsars([timed, bare], [])
        assert with_orbit.elements is not None
        assert with_orbit.elements.inclination == pytest.approx(137.506)
        assert without.elements is None

    def test_the_pulsar_of_an_x_ray_binary(self):
        """Fortin lists PSR B1259-63 by name, and XSS J12270-4859 0.1″ from
        PSR J1227-4853. A Fortin binary 1.4″ away in a cluster is another."""
        arcsec = 1 / 3600
        named = replace(
            record("J1302-6350", "MS[a]", ra=195.7, dec=-63.8), name="PSR B1259-63"
        )
        rows = [
            fortin(Main_ID="PSR B1259-63", RAdeg=195.7, DEdeg=-63.7),
            fortin(Main_ID="XSS J12270-4859", RAdeg=10.0, DEdeg=20.0 + 0.1 * arcsec),
        ]
        xray = xrb.read_xray_binaries(
            papers=[], lmxb=[], hmxb=rows, watchdog=[], blackcat=[]
        ).rows
        near = record("J1227-4853", "MS[a]")
        apart = record("J0024-7204X", "He[a]", dec=20.0 + 1.4 * arcsec)
        found = binary_pulsars([named, near, apart], xray)
        assert [item.psrj for item in found] == ["J0024-7204X"]
        assert {item.source for item in xray} == {FORTIN_HMXB}


PULSAR_KEY = 80


def systems_of(pulsars: list[BinaryPulsar], point_name: str):
    """The built systems and the drawn stars of `pulsars`, whose ATNF rows
    are the point PULSAR_KEY named `point_name`."""
    pairs = pulsar_pairs(pulsars)
    resolver = FakeResolver(
        {("atnf", "psrcat", item.psrj): PULSAR_KEY for item in pulsars},
        [fact(PULSAR_KEY, 10.0, 20.0, 18.0, name=point_name)],
    )
    inputs = Inputs(orbits=pairs, pulsars={item.psrj: item for item in pulsars})
    systems = build(inputs, resolver)
    return systems, drawn.draw(systems, inputs, resolver)


WHITE_DWARF = BinaryPulsar("J0001+0001", "PSR J0001+0001", "white dwarf", 1.5, 0.1, 0.2)


class TestSystem:
    """The point of the pulsar's ATNF row holds the pulsar and its companion,
    which the timing gives a period, an eccentricity and a mass."""

    def test_the_point_holds_the_pair(self):
        systems, _ = systems_of([WHITE_DWARF], "PSR J0001+0001")
        (point,) = systems.nodes.filter(systems.nodes["point"]).to_pylist()
        assert (point["key"], point["evidence"]) == (PULSAR_KEY, ATNF_PSRCAT)
        assert point["class"] == "binary star"
        entries = systems.members.filter(
            pc.equal(systems.members["node"], point["node"])
        )
        assert entries["source"].to_pylist() == [ATNF_PSRCAT] * 2
        assert entries["known"].to_pylist() == [None, ["pulsar timing"]]
        assert entries["period"].to_pylist() == [None, pytest.approx(1.5)]
        assert entries["mass"].to_pylist() == [None, pytest.approx(0.2)]

    def test_the_members(self):
        systems, found = systems_of([WHITE_DWARF], "PSR J0001+0001")
        pulsar, companion = found.held.to_pylist()
        assert (pulsar["tag"], pulsar["own_name"], pulsar["class"]) == (
            "pulsar",
            None,
            "pulsar",
        )
        assert (companion["tag"], companion["own_name"], companion["class"]) == (
            "companion",
            None,
            "white dwarf",
        )
        assert pulsar["letter"] is None and companion["letter"] is None
        (number,) = found.names
        assert found.names == found.pulsar_points == {number: "PSR J0001+0001"}
        assert held_names(systems, found.held, found.names, Counter()) == [None, None]

    def test_an_optical_companion_keeps_its_stars_name(self):
        """The ATNF row claims the star that SIMBAD links to the pulsar: that
        star is the point, and the companion keeps its name."""
        systems, found = systems_of([WHITE_DWARF], "AY Sex")
        assert found.held["own_name"].to_pylist() == [None, "AY Sex"]
        names = held_names(systems, found.held, found.names, Counter())
        assert names == [None, "AY Sex"]
        _, found = systems_of([WHITE_DWARF], "Gaia DR4 123")
        assert found.held["own_name"].to_pylist() == [None, None]

    def test_an_x_ray_binary_of_the_point_comes_first(self):
        xray, held = xrb.system_pairs(
            xrb.read_xray_binaries(
                papers=[],
                lmxb=[fortin(Main_ID="X", Compact="BH", Gaia_ID=5)],
                hmxb=[],
                watchdog=[],
                blackcat=[],
            )
        )
        pairs = pulsar_pairs([WHITE_DWARF])
        resolver = FakeResolver(
            {
                ("atnf", "psrcat", WHITE_DWARF.psrj): PULSAR_KEY,
                ("gaia", "dr3", "5"): PULSAR_KEY,
            },
            [fact(PULSAR_KEY, 10.0, 20.0, 18.0)],
        )
        inputs = Inputs(
            orbits=pa.concat_tables([xray, pairs]),
            xray=held,
            pulsars={WHITE_DWARF.psrj: WHITE_DWARF},
        )
        systems = build(inputs, resolver)
        (point,) = systems.nodes.filter(systems.nodes["point"]).to_pylist()
        assert point["evidence"] == FORTIN_LMXB
        found = drawn.draw(systems, inputs, resolver)
        assert found.counts["binary pulsars whose point holds another pair"] == 1
        assert not found.pulsar_points

    def test_the_timing_orbit_draws(self):
        """A pair with a timing orbit draws it, with the barycentre of its two
        masses. A pair without one has no orbit."""
        entry = Pulsar(
            "J0001+0001", values={k: (v, None, "r") for k, v in J0437.items()}
        )
        (timed,) = binary_pulsars(
            [replace(record("J0001+0001", "He[a]"), entry=entry)], []
        )
        _, found = systems_of([timed], "PSR J0001+0001")
        (orbit,) = found.orbits.to_pylist()
        assert orbit["period_source"] == orbit["inclination_source"] == ATNF_PSRCAT
        assert orbit["mass_ratio_source"] == ATNF_PSRCAT
        assert orbit["inclination"] == pytest.approx(137.506)
        assert orbit["semi_major_axis"] == pytest.approx(0.0744, abs=1e-4)
        assert orbit["computed"] == ["semi_major_axis"]
        assert orbit["barycentre"] == pytest.approx(0.224 / 1.669, abs=1e-3)
        assert orbit["assumed"] == ["node"]
        _, found = systems_of([WHITE_DWARF], "PSR J0001+0001")
        assert not found.orbits.num_rows

    def test_a_timing_orbit_with_no_mass_names_its_masses_assumed(self):
        entry = Pulsar(
            "J0001+0001",
            values={k: (v, None, "r") for k, v in J0437.items() if k != "M2"},
        )
        (timed,) = binary_pulsars(
            [replace(record("J0001+0001", "He[a]"), entry=entry)], []
        )
        _, found = systems_of([timed], "PSR J0001+0001")
        (orbit,) = found.orbits.to_pylist()
        assert orbit["mass_ratio_source"] == ATNF_PSRCAT
        assert orbit["assumed"] == ["masses", "node"]

    def test_no_point(self):
        pairs = pulsar_pairs([WHITE_DWARF])
        inputs = Inputs(orbits=pairs, pulsars={WHITE_DWARF.psrj: WHITE_DWARF})
        resolver = FakeResolver({}, [])
        systems = build(inputs, resolver)
        found = drawn.draw(systems, inputs, resolver)
        assert found.counts["binary pulsars that the builder holds on no point"] == 1


class TestTimingDistance:
    """A pulsar's point with no Point source distance votes with its Pulsar
    timing distance, so the system that it roots and its held stars have a
    place. A Point source distance stays first."""

    @staticmethod
    def facts() -> dict[int, dict]:
        empty = merge_by_source_order(
            FACT_POINT, pa.table({"id": pa.array([], "int64")})
        )
        point = pa.Table.from_pylist(
            [
                {"id": 2, "distance": 500.0, "distance_source": "reyle-2021"},
                {"id": 3},
            ],
            schema=empty.schema,
        )
        timing = pa.table(
            {
                "id": pa.array([1, 2, 3, 4], pa.int64()),
                "distance": pa.array([2000.0, 900.0, 4000.0, None], pa.float32()),
                "distance_lower": pa.array([1800.0, None, None, None], pa.float32()),
                "distance_upper": pa.array([2200.0, None, None, None], pa.float32()),
                "distance_method": ["parallax", "ymw16", "ymw16", None],
                "distance_source": [ATNF_PSRCAT] * 3 + [None],
            }
        )
        keys = [1, 2, 3, 4]
        positions = pa.table(
            {
                "key": pa.array(keys, pa.int64()),
                **{
                    name: pa.array([10.0] * 4, pa.float64())
                    for name in ("ra", "dec", "pmra", "pmdec", "mag")
                },
            }
        )
        meta = pa.table(
            {
                "id": pa.array([], pa.int64()),
                "name": pa.array([], pa.string()),
                "name_source": pa.array([], pa.string()),
            }
        )
        found = point_facts(positions, point, meta, None, timing)
        return {row["key"]: row for row in found.to_pylist()}

    def test_a_pulsar_with_no_point_source_row(self):
        row = self.facts()[1]
        assert row["vote"] == pytest.approx(0.5)
        assert row["vote_source"] == ATNF_PSRCAT
        # A timing parallax is a measured parallax.
        assert row["vote_rank"] == PARALLAX

    def test_a_point_source_distance_comes_first(self):
        found = self.facts()
        assert found[2]["vote"] == pytest.approx(2.0)
        assert found[2]["vote_source"] == "reyle-2021"
        assert found[3]["vote"] == pytest.approx(0.25)
        assert found[3]["vote_source"] == ATNF_PSRCAT

    def test_no_timing_distance_no_vote(self):
        assert self.facts()[4]["vote"] is None
