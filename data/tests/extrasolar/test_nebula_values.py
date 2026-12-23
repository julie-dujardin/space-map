"""Tests of the nebula value catalogues, links and adopted distances."""

import io
import tarfile

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.nebulae import (
    clouds,
    distances,
    planetary,
    remnants,
    values,
)
from space_map_data.extrasolar.nebulae.match import (
    HII,
    PLANETARY,
    REMNANT,
    SYMBIOTIC,
    NebulaMatcher,
    Sky,
)
from space_map_data.extrasolar.nebulae.values import Given, NebulaValues
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import FREW_2016
from tests.extrasolar.export_registry import star, write_registry

HASH_ID = ("hash", "v163")


def _matcher(names: list[list[str]], classes: list[str]) -> NebulaMatcher:
    """A matcher that knows one nebula per entry, minted by HASH."""
    matcher = NebulaMatcher({"NGC 2246": "Rosette"})
    n = len(names)
    matcher.match(
        HASH_ID,
        [str(i) for i in range(n)],
        pa.array(names, pa.list_(pa.string())),
        np.zeros(n, np.int64),
        [None] * n,
        Sky.of(np.arange(n) * 10.0, np.zeros(n), np.full(n, 0.01), 0.001, classes),
    )
    return matcher


class TestReach:
    """`NebulaMatcher.reach` finds the one nebula that a row's names name."""

    def test_first_name_that_reaches_one_nebula_wins(self):
        matcher = _matcher([["PN G000.0-06.8", "H 1-62"], ["Sh 2-1"]], [PLANETARY, HII])
        reached = matcher.reach(
            [["PN G000.0-06.8"], ["nothing", "H 1-62"]], [PLANETARY]
        )
        assert reached.claims == [(*HASH_ID, "0"), (*HASH_ID, "0")]
        assert reached.ra.tolist() == [0.0, 0.0]

    def test_other_class_and_unknown_names_reach_none(self):
        matcher = _matcher([["PN G000.0-06.8"], ["Sh 2-1"]], [PLANETARY, HII])
        reached = matcher.reach([["Sh 2-1"], ["PN G999.9+99.9"]], [PLANETARY])
        assert reached.claims == [None, None]
        assert np.isnan(reached.ra).all()

    def test_sizes_reach_every_class_of_hash_and_distances_its_planetaries(self):
        matcher = _matcher([["PN G010.8+18.0"]], [SYMBIOTIC])
        names = [["PN G010.8+18.0"]]
        for sizes in (planetary.Tylenda2003, planetary.Acker1992):
            assert matcher.reach(names, sizes.classes).claims == [(*HASH_ID, "0")]
        for distances_ in (planetary.Frew2016, planetary.Deng2026):
            assert matcher.reach(names, distances_.classes).claims == [None]

    def test_name_of_two_nebulae_is_a_conflict(self):
        matcher = _matcher([["Twin"], ["Twin"]], [PLANETARY, PLANETARY])
        reached = matcher.reach([["Twin", "PN G1"]], [PLANETARY])
        assert reached.claims == [None]
        assert reached.conflict.tolist() == [True]


class Rows(NebulaValues):
    """A value catalogue of fixed rows."""

    def read(self) -> Given:
        return Given(
            ["a", "b"],
            [["PN G000.0-06.8"], ["PN G999.9+99.9"]],
            {"distance": np.array([7000.0, 1.0]), "distance_method": "statistical"},
        )


class TestNebulaValues:
    """A value catalogue claims the nebula its row names and mints nothing."""

    def test_batches_claim_the_nebula_at_its_point(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])
        source = values.source(FREW_2016, "frew-2016", "a4")
        given = Rows(source=source, classes=(PLANETARY,), matcher=matcher)
        given.match()
        (batch,) = given.batches()
        assert batch["catalogue_id"].to_pylist() == ["a"]
        assert batch["mint"].to_pylist() == [False]
        assert batch["claims"].to_pylist() == [
            [{"catalogue": "hash", "release": "v163", "catalogue_id": "0"}]
        ]
        assert batch["distance"].to_pylist() == [7000.0]
        assert batch["distance_method"].to_pylist() == ["statistical"]
        assert not source.permanent

    def test_a_repeated_id_keeps_its_first_row(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])

        class Twice(NebulaValues):
            def read(self) -> Given:
                return Given(
                    ["a", "a"],
                    [["PN G000.0-06.8"]] * 2,
                    {"distance": np.array([3460.0, 3463.0])},
                )

        given = Twice(
            source=values.source(FREW_2016, "frew-2016", "a4"),
            classes=(PLANETARY,),
            matcher=matcher,
        )
        given.match()
        (batch,) = given.batches()
        assert batch["catalogue_id"].to_pylist() == ["a"]
        assert batch["distance"].to_pylist() == [3460.0]

    def test_of_the_rows_of_one_nebula_the_best_method_stays(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])

        class Two(NebulaValues):
            def read(self) -> Given:
                return Given(
                    ["a", "b"],
                    [["PN G000.0-06.8"]] * 2,
                    {
                        "distance": np.array([3000.0, 3100.0]),
                        "distance_error": np.array([100.0, 600.0]),
                        "distance_method": ["statistical", "parallax"],
                    },
                )

        given = Two(
            source=values.source(FREW_2016, "frew-2016", "a4"),
            classes=(PLANETARY,),
            matcher=matcher,
        )
        given.match()
        (batch,) = given.batches()
        assert batch["catalogue_id"].to_pylist() == ["b"]

    def test_of_the_rows_of_one_nebula_a_parallax_without_error_ranks_broad(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])

        class Two(NebulaValues):
            def read(self) -> Given:
                return Given(
                    ["a", "b"],
                    [["PN G000.0-06.8"]] * 2,
                    {
                        "distance": np.array([3000.0, 220.0]),
                        "distance_error": np.array([600.0, np.nan]),
                        "distance_method": ["statistical", "parallax"],
                    },
                )

        given = Two(
            source=values.source(FREW_2016, "frew-2016", "a4"),
            classes=(PLANETARY,),
            matcher=matcher,
        )
        given.match()
        (batch,) = given.batches()
        assert batch["catalogue_id"].to_pylist() == ["a"]

    def test_of_the_rows_of_one_nebula_one_within_its_error_loses(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])

        class Two(NebulaValues):
            def read(self) -> Given:
                return Given(
                    ["a", "b"],
                    [["PN G000.0-06.8"]] * 2,
                    {
                        "distance": np.array([3000.0, 220.0]),
                        "distance_error": np.array([np.nan, 300.0]),
                        "distance_method": ["statistical", "parallax"],
                    },
                )

        given = Two(
            source=values.source(FREW_2016, "frew-2016", "a4"),
            classes=(PLANETARY,),
            matcher=matcher,
        )
        given.match()
        (batch,) = given.batches()
        assert batch["catalogue_id"].to_pylist() == ["a"]

    def test_of_the_rows_of_one_nebula_the_smallest_relative_error_stays(self):
        matcher = _matcher([["PN G000.0-06.8"]], [PLANETARY])

        class Three(NebulaValues):
            def read(self) -> Given:
                return Given(
                    ["a", "b", "c"],
                    [["PN G000.0-06.8"]] * 3,
                    {
                        "distance": np.array([3000.0, 3100.0, 1000.0]),
                        "distance_error": np.array([np.nan, 300.0, 200.0]),
                    },
                )

        given = Three(
            source=values.source(FREW_2016, "frew-2016", "a4"),
            classes=(PLANETARY,),
            matcher=matcher,
        )
        given.match()
        (batch,) = given.batches()
        # 300 of 3100 is less than 200 of 1000.
        assert batch["catalogue_id"].to_pylist() == ["b"]


class TestReaders:
    """The parsers of the LaTeX and pipe tables."""

    def test_frew_rows_reads_table_a4(self):
        text = (
            "\\caption*{Table A4: x}\\\\\n"
            "000.0$-$06.8&H~1-62&$       5.0$&$       4.0$&$0.49 \\pm 0.29$&$1,3$"
            "&$-1.25 \\pm 0.29$&$     -1.12$&$6.97 \\pm 2.43$&$...$"
            "&$1.22 \\pm 0.46$&C\\\\\n\\end{longtable}"
        )
        (cells,) = planetary.frew_rows(text)
        assert cells[0] == "000.0$-$06.8"
        assert planetary._value(cells[8]) == (6.97, 2.43)
        assert np.isnan(planetary._value(cells[9])[0])

    def test_frew_keeps_the_axes_and_reddening_of_its_brightness(self, tmp_path):
        text = (
            b"\\caption*{Table A4: x}\\\\\n"
            b"002.8$-$02.2&Pe~2-12&$      10.5$&$       5.0$&$0.96 \\pm 0.31$&$1$"
            b"&$-2.50 \\pm 0.32$&$     -0.78$&$9.52 \\pm 3.45$&$...$&$...$&...\\\\\n"
            b"\\end{longtable}"
        )
        path = tmp_path / "frew.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            member = tarfile.TarInfo(planetary.FREW_MEMBER)
            member.size = len(text)
            archive.addfile(member, io.BytesIO(text))
        columns = planetary.Frew2016(path=path).read().columns
        assert columns["halpha_surface_major_axis"] == pytest.approx([10.5])
        assert columns["halpha_surface_minor_axis"] == pytest.approx([5.0])
        assert columns["halpha_surface_ebv"] == pytest.approx([0.96])
        assert columns["log_halpha_surface_brightness"] == pytest.approx([-2.5])

    def test_green_names_spell_a_zero_latitude_both_ways(self):
        assert remnants.green_names("G0.3+0.0") == [
            "SNR G000.3+00.0",
            "SNR G000.3-00.0",
        ]
        assert remnants.green_names("G21.5-0.9") == ["SNR G021.5-00.9"]

    def test_methods_become_keys_and_mark_kinematic(self):
        assert remnants.method("Kinematic distance") == "kinematic"
        assert remnants.method("MC association") == "association"
        assert remnants.method("Proper motion + v _shock") == "expansion"
        assert remnants.method("GC") == "galactic-centre"
        assert remnants.method("A method of a later release") == (
            "A method of a later release"
        )
        assert "association" in remnants.ACCURATE
        assert remnants.method("Norma arm") == "spiral-arm"
        assert "spiral-arm" not in remnants.ACCURATE

    def test_acker_references_name_the_works_it_compiles(self, tmp_path):
        path = tmp_path / "refs.dat"
        path.write_text(
            "71..9065 == CAHN  J.H.,  KALER  J.B.  <Astrophys.  J.  Suppl.  Ser.\n"
            "71..9065 22,319-368>\n"
            "83...423 == DRILLING J.S.  <Astrophys. J.  270, L13-L15>\n"
            "CS90     == Schohn C.\n"
            "CS90     <Private communication>\n"
            "CK88     == Cahn J.H., Kaler J.B.\n"
            "CK88     <Private communication>\n"
        )
        known = planetary.acker_references(path)
        assert known == {
            "71..9065": "1971ApJS...22..319C",
            "83...423": "1983ApJ...270L..13D",
            "CS90": None,
            "CK88": "Cahn J.H., Kaler J.B., Private communication",
        }
        assert planetary.cited(
            ["88..0000, 71..9065", "CS 90", "CS 90, 83...423", "XX99", ""], known
        ) == ["1971ApJS...22..319C", None, "1983ApJ...270L..13D", "", ""]

    def test_zucker_names_spell_each_part(self):
        assert clouds.names("Ophiuchus_L1688") == ["LDN 1688", "Ophiuchus L1688"]
        assert clouds.names("L1333") == ["LDN 1333", "L1333"]
        assert clouds.names("Cepheus_Near") == ["Cepheus Near"]

    def test_links_keep_the_first_row_of_a_holder(self):
        holder = (*HASH_ID, "1")
        table = values.links_of(
            [holder, holder, None], ("gaia", "dr3"), ["7", "8", "9"]
        )
        assert table["parent"].to_pylist() == [
            {"catalogue": "gaia", "release": "dr3", "catalogue_id": "7"}
        ]

    def test_central_stars_rank_gonzalez_santamaria_over_chornay_walton(self, tmp_path):
        gonzalez = tmp_path / "tablea1.tsv"
        gonzalez.write_text(
            "#Table\tJ_A_A_656_A51_tablea1:\n"
            "recno\tPNG\tOName\tGaiaEDR3\tGroup\n"
            " \t \t \t \t \n"
            "--------\t---\t---\t---\t-\n"
            "1\tPN G001.0+01.0 \tOne \t11\tA\n"
            "2\tPN G002.0+02.0 \tTwo \t22\tB\n"
            "3\tPN G003.0+03.0 \tThree \t33\tC\n"
        )

        def chornay(png: str, gaia: str, reliability: float) -> str:
            line = f"{png:<11} {'':<31} {gaia:>19}".ljust(109)
            return f"{line}{reliability:<19}\n"

        walton = tmp_path / "tablea1.dat"
        walton.write_text(
            chornay("001.0+01.0", "91", 0.99)
            + chornay("003.0+03.0", "93", 0.95)
            + chornay("004.0+04.0", "94", 0.99)
            + chornay("005.0+05.0", "95", 0.5)
        )
        pngs = ["001.0+01.0", "002.0+02.0", "003.0+03.0", "004.0+04.0", "005.0+05.0"]
        matcher = _matcher([[f"PN G{p}"] for p in pngs], [PLANETARY] * len(pngs))
        table = planetary.central_stars(matcher, gonzalez, walton)
        linked = [
            (child["catalogue_id"], parent["catalogue_id"])
            for child, parent in zip(
                table["child"].to_pylist(), table["parent"].to_pylist(), strict=True
            )
        ]
        # Group C is no identification, so only Chornay & Walton's star is left.
        assert linked == [
            ("0", "11"),
            ("1", "22"),
            ("0", "91"),
            ("2", "93"),
            ("3", "94"),
        ]

    def test_pulsars_need_a_certain_psr_and_a_j_name(self, tmp_path):
        path = tmp_path / "snrcat.csv"
        path.write_text(
            "downloaded\nG;context;remnant\n"
            "G184.6-05.8;contains PSR B0531+21 = J0534+2200;PSR,PWN\n"
            "G000.0+00.0;PSR J1747-2809?;PSR?\n"
            "G260.4-03.4;contains CCO RX J0822-4300 and PSR J0821-4300;PSR\n"
            "G040.5-00.5;close to PSR J1907+0602 + PWN G40.16-0.89?;PSR\n"
        )
        names = ["SNR G184.6-05.8", "SNR G000.0+00.0", "SNR G260.4-03.4"]
        matcher = _matcher([*([n] for n in names), ["SNR G040.5-00.5"]], [REMNANT] * 4)
        table = remnants.pulsars(matcher, path)
        assert [p["catalogue_id"] for p in table["parent"].to_pylist()] == [
            "J0534+2200",
            "J0821-4300",
        ]


def _nebulae(**given: list) -> pa.Table:
    """Extended rows of `distances.EXTENDED_COLUMNS`, null where not given."""
    n = len(given["id"])
    types = {
        "id": pa.int64(),
        "distance_method": pa.string(),
        "distance_low_accuracy": pa.bool_(),
        "distance_source": pa.string(),
        "distance_reference": pa.string(),
    }
    return pa.table(
        {
            name: pa.array(given.get(name, [None] * n), types.get(name, pa.float64()))
            for name in distances.EXTENDED_COLUMNS
        }
    )


class TestAdoptedDistance:
    """The adopted distance of a nebula: its own, its star's or its host's."""

    def test_star_own_and_host_candidates(self, tmp_path):
        built = write_registry(
            tmp_path, [star(10.0, 10.0, parallax=2.0), star(20.0, 5.0, flagged=True)]
        )
        registry = Registry(built.root)
        good, flagged = built.ids
        rows = _nebulae(
            id=[101, 102, 103, 104],
            distance=[400.0, 3000.0, None, None],
            distance_error=[100.0, 1000.0, None, None],
            distance_method=["dust", "statistical", None, None],
            distance_low_accuracy=[False, True, None, None],
            distance_source=["zucker-2020", "frew-2016", None, None],
            distance_reference=["2020A&A...633A..51Z", None, None, None],
        )
        links = {
            distances.CENTRAL_STAR: (
                np.array([101, 102, 103]),
                np.array([good, good, flagged]),
            )
        }
        galaxies = distance.Adopted(
            np.array([0.05]), np.array([0.001]), pa.array(["trgb"])
        )
        table, _ = distances.columns(
            registry,
            1,
            rows,
            links,
            np.array([0, 0, 0, 900]),
            np.array([900]),
            galaxies,
            home=1,
        )
        out = table.to_pydict()
        assert out["central_star"] == [good, good, flagged, None]
        # 500 pc ± 10 from the star beats 400 ± 100 of its own.
        assert out["adopted_method"] == ["star", "star", None, "host"]
        assert np.isclose(out["adopted_distance"][0], 500.0)
        assert np.isclose(out["adopted_distance"][3], 50000.0)
        assert out["adopted_low_accuracy"] == [False, False, None, False]
        # The star's astrometry gave the distance, with no paper; the host credits its own.
        assert out["adopted_source"] == ["gaia-dr4", "gaia-dr4", None, None]
        assert out["adopted_reference"] == [None, None, None, None]

    def test_a_star_placed_without_its_parallax_gives_none(self, tmp_path):
        built = write_registry(tmp_path, [star(10.0, 10.0, snr=2.0, distance=300.0)])
        rows = _nebulae(id=[301])
        links = {distances.CENTRAL_STAR: (np.array([301]), np.array(built.ids))}
        table, _ = distances.columns(
            Registry(built.root),
            1,
            rows,
            links,
            np.array([0]),
            np.zeros(0, np.int64),
            distance.Adopted(np.zeros(0), np.zeros(0), pa.array([], pa.string())),
            home=1,
        )
        assert table["central_star"].to_pylist() == built.ids
        assert table["adopted_distance"].to_pylist() == [None]

    def test_a_part_takes_its_whole_distance(self, tmp_path):
        built = write_registry(tmp_path, [star(10.0, 10.0)])
        rows = _nebulae(
            id=[201, 202],
            distance=[700.0, None],
            distance_error=[50.0, None],
            distance_method=["kinematic", None],
            distance_low_accuracy=[True, None],
            distance_source=["ranasinghe-leahy-2022", None],
            distance_reference=["1973PASP...85..579T", None],
        )
        table, _ = distances.columns(
            Registry(built.root),
            1,
            rows,
            {},
            np.array([0, 201]),
            np.zeros(0, np.int64),
            distance.Adopted(np.zeros(0), np.zeros(0), pa.array([], pa.string())),
            home=1,
        )
        out = table.to_pydict()
        assert out["adopted_method"] == ["kinematic", "whole"]
        assert np.allclose(out["adopted_distance"], [700.0, 700.0])
        assert out["adopted_low_accuracy"] == [True, True]
        assert out["adopted_source"] == ["ranasinghe-leahy-2022"] * 2
        assert out["adopted_reference"] == ["1973PASP...85..579T"] * 2

    def test_low_accuracy_follows_the_own_distance(self, tmp_path):
        built = write_registry(tmp_path, [star(10.0, 10.0)])
        rows = _nebulae(
            id=[101],
            distance=[3000.0],
            distance_error=[1000.0],
            distance_method=["statistical"],
            distance_low_accuracy=[True],
            distance_source=["frew-2016"],
        )
        table, _ = distances.columns(
            Registry(built.root),
            1,
            rows,
            {},
            np.array([0]),
            np.zeros(0, np.int64),
            distance.Adopted(np.zeros(0), np.zeros(0), pa.array([], pa.string())),
            home=1,
        )
        assert table["adopted_low_accuracy"].to_pylist() == [True]
        assert table["adopted_method"].to_pylist() == ["statistical"]


class TestDisprovedCentralStars:
    """A central star that would make its nebula too large for a planetary
    nebula, far beyond the nebula's own distance, is not its star."""

    def test_size_and_a_sound_nearer_distance_must_both_disprove(self):
        # EGB 9: 377″ × 234″, its dust distance 900 ± 80 pc, its star 5264 ± 272.
        cases = [
            (5264.0, 272.0, 900.0, 80.0, 234.0, True),
            (5264.0, 272.0, 4800.0, 500.0, 234.0, False),  # the own distance agrees
            (5264.0, 272.0, np.nan, np.nan, 234.0, False),  # no own distance
            (5264.0, 272.0, 900.0, 80.0, np.nan, True),  # the major axis alone
            (np.nan, np.nan, 900.0, 80.0, 234.0, False),  # no star distance
            (2000.0, 100.0, 900.0, 80.0, 234.0, False),  # a radius PNe have
            (5264.0, 272.0, 900.0, 900.0, 234.0, False),  # own not above its error
            (5264.0, 272.0, 900.0, 1800.0, 234.0, False),  # own bound reaches half
            (5264.0, 272.0, 900.0, np.nan, 234.0, False),  # own without error
            (5264.0, 272.0, 900.0, 0.0, 234.0, False),  # own error of 0
            (5264.0, np.nan, 900.0, 80.0, 234.0, False),  # star without error
            (5264.0, 0.0, 900.0, 80.0, 234.0, False),  # star error of 0
            (5264.0, 5264.0, 900.0, 80.0, 234.0, False),  # star not above its error
            (5264.0, 4000.0, 900.0, 80.0, 234.0, False),  # star bound reaches twice
        ]
        star_d, star_e, own, own_e, minor, expected = zip(*cases, strict=True)
        found = distances.disproved(
            np.array(star_d),
            np.array(star_e),
            np.array(own),
            np.array(own_e),
            np.full(len(cases), 377.0),
            np.array(minor),
        )
        assert found.tolist() == list(expected)

    def test_the_next_star_stands_in_and_the_own_distance_follows(self, tmp_path):
        far, near = 5264.0, 909.0
        built = write_registry(
            tmp_path,
            [
                star(10.0, 10.0, parallax=1000 / far),
                star(20.0, 5.0, parallax=1000 / near),
            ],
        )
        distant, close = built.ids
        rows = _nebulae(
            id=[501, 502, 503, 504, 505],
            major_axis=[377.0] * 5,
            minor_axis=[234.0] * 5,
            distance=[900.0, 900.0, 4800.0, None, 900.0],
            distance_error=[80.0, 80.0, 500.0, None, 80.0],
            distance_method=["dust", "dust", "dust", None, "dust"],
            distance_low_accuracy=[True, True, True, None, True],
            distance_source=["deng-2026", "deng-2026", "deng-2026", None, "deng-2026"],
        )
        links = {
            distances.CENTRAL_STAR: (
                np.array([501, 501, 502, 503, 504, 505, 505]),
                np.array([distant, close, distant, distant, distant, 0, close]),
            )
        }
        table, _ = distances.columns(
            Registry(built.root),
            1,
            rows,
            links,
            np.zeros(5, np.int64),
            np.zeros(0, np.int64),
            distance.Adopted(np.zeros(0), np.zeros(0), pa.array([], pa.string())),
            home=1,
        )
        out = table.to_pydict()
        # 503 is as large at its own distance and 504 has none, so their star
        # stands; 505's first star is not in the registry, which ends its search.
        assert out["central_star"] == [close, None, distant, distant, None]
        assert out["adopted_method"] == ["star", "dust", "star", "star", "dust"]
        assert np.allclose(out["adopted_distance"], [near, 900.0, far, far, 900.0])

    def test_an_unknown_illuminating_star_leaves_the_next_one(self, tmp_path):
        built = write_registry(tmp_path, [star(10.0, 10.0)])
        links = {
            distances.ILLUMINATING_STAR: (
                np.array([601, 601]),
                np.array([0, *built.ids]),
            )
        }
        table, _ = distances.columns(
            Registry(built.root),
            1,
            _nebulae(id=[601]),
            links,
            np.zeros(1, np.int64),
            np.zeros(0, np.int64),
            distance.Adopted(np.zeros(0), np.zeros(0), pa.array([], pa.string())),
            home=1,
        )
        assert table["illuminating_star"].to_pylist() == built.ids


class TestMagellanicTables:
    """The LaTeX rows of Bozzetto 2017 and Maggi 2019."""

    def test_rows_between_the_markers(self):
        text = (
            "\\label{tab:x}\n\\startdata\n"
            "0453-6829 & LHG\\,1 & 04$^{h}$53$^{m}$37.2$^{s}$ &"
            " --68\\degr29\\arcmin28\\arcsec & 120$\\times$123 & 20 & 29.4 &"
            " --0.34$\\pm$0.01 & 0.2100 & 0.7730 & CCpwn & 13500\\\\\n"
            "\\smallskip\n%0454-6712 & commented\\\\\n\\end{longrotatetable}"
        )
        (cells,) = remnants.table_rows(text, "label{tab:x}", "\\end{longrotatetable}")
        assert remnants._latex(cells[1]) == "LHG 1"
        assert np.isclose(remnants._sexagesimal(cells[2], True), 73.405)
        assert np.isclose(
            remnants._sexagesimal(remnants._latex(cells[3]), False), -68.4911, atol=1e-4
        )
        assert remnants._pm(cells[7]) == -0.34
        assert remnants._pm("\\nodata") != remnants._pm("\\nodata")
