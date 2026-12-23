"""Tests for the matching of nebulae across catalogues."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.extrasolar.nebulae.match import (
    CLAIM,
    DARK,
    HII,
    LEFT,
    MOLECULAR,
    NAME,
    NEBULA,
    NEW,
    PLANETARY,
    POSITION,
    PROTOPLANETARY,
    REFLECTION,
    REMNANT,
    SYMBIOTIC,
    NebulaMatcher,
    Sky,
)

FIRST, SECOND, THIRD = ("first", "1"), ("second", "1"), ("third", "1")
PARTS = {"NGC 6960": "Cygnus Loop", "NGC 2238": "Rosette"}


def match(
    matcher: NebulaMatcher,
    catalogue: tuple[str, str],
    rows: list[dict],
    apart: frozenset[str] = frozenset(),
    claiming: bool = False,
    parts: dict[str, str] | None = None,
):
    """One row per dict: id, ra, dec (deg), radius and error (deg), class,
    names, common names with their SIMBAD objects, oid, mint."""
    return matcher.match(
        catalogue,
        [row["id"] for row in rows],
        pa.array([row.get("names", []) for row in rows], pa.list_(pa.string())),
        np.array([row.get("oid", 0) for row in rows], np.int64),
        [row.get("claim") for row in rows],
        Sky.of(
            np.array([row["ra"] for row in rows], float),
            np.array([row.get("dec", 0.0) for row in rows], float),
            np.array([row.get("radius", np.nan) for row in rows], float),
            np.array([row.get("error", 1 / 60) for row in rows]),
            [row.get("class", HII) for row in rows],
        ),
        apart,
        np.array([row.get("mint", True) for row in rows], bool),
        claiming,
        parts,
        [row.get("common", {}) for row in rows],
    )


class TestPosition:
    """A row matches a nebula within the smaller extent, of a similar size
    and an agreeing class."""

    def test_within_the_smaller_extent(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5}])
        found = match(
            matcher,
            SECOND,
            [
                {"id": "near", "ra": 10.3, "radius": 0.4},
                {"id": "far", "ra": 20, "radius": 0.4},
            ],
        )
        assert found.how.tolist() == [POSITION, NEW]
        assert found.claims[0] == (*FIRST, "a")
        assert found.ra[0] == pytest.approx(10)

    def test_outside_the_smaller_extent(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 2.0}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 11, "radius": 0.8}])
        assert found.how.tolist() == [NEW]

    def test_far_apart_within_a_big_extent(self):
        matcher = NebulaMatcher()
        match(
            matcher, FIRST, [{"id": "big", "ra": 100, "radius": 6.0, "class": NEBULA}]
        )
        found = match(matcher, SECOND, [{"id": "b", "ra": 104, "radius": 5.0}])
        assert found.how.tolist() == [POSITION]

    def test_an_extent_of_zero_is_unknown(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.0, "class": DARK}])
        found = match(
            matcher, SECOND, [{"id": "b", "ra": 10, "radius": 0.05, "class": DARK}]
        )
        assert found.how.tolist() == [POSITION]

    def test_sizes_too_different(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 1.0}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 10, "radius": 0.2}])
        assert found.how.tolist() == [NEW]

    @pytest.mark.parametrize(
        ("first", "second", "how"),
        [
            (HII, NEBULA, POSITION),
            (NEBULA, REFLECTION, POSITION),
            (REMNANT, HII, NEW),
            (DARK, NEBULA, NEW),
            (MOLECULAR, DARK, NEW),
            # A protoplanetary nebula is a kind of reflection nebula.
            (PROTOPLANETARY, REFLECTION, POSITION),
            (REFLECTION, PROTOPLANETARY, POSITION),
            (PLANETARY, REFLECTION, NEW),
            (SYMBIOTIC, REFLECTION, NEW),
            (SYMBIOTIC, NEBULA, POSITION),
        ],
    )
    def test_classes_agree(self, first, second, how):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5, "class": first}])
        found = match(
            matcher, SECOND, [{"id": "b", "ra": 10, "radius": 0.5, "class": second}]
        )
        assert found.how.tolist() == [how]

    def test_one_row_per_nebula(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5}])
        found = match(
            matcher,
            SECOND,
            [
                {"id": "off", "ra": 10.2, "radius": 0.5},
                {"id": "on", "ra": 10.0, "radius": 0.5},
            ],
        )
        assert found.how.tolist() == [NEW, POSITION]

    def test_a_class_kept_apart(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "snr", "ra": 10, "radius": 0.1, "class": REMNANT},
                {
                    "id": "n63a",
                    "ra": 20,
                    "radius": 0.1,
                    "names": ["N 63A"],
                    "class": REMNANT,
                },
                {"id": "h2", "ra": 40, "radius": 0.1},
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "a", "ra": 10, "radius": 0.1, "class": NEBULA},
                {"id": "b", "ra": 20, "radius": 0.1, "names": ["N 63A"]},
                {"id": "c", "ra": 40, "radius": 0.1, "class": NEBULA},
            ],
            frozenset({REMNANT}),
        )
        assert found.how.tolist() == [NEW, NEW, POSITION]
        assert found.conflict.tolist() == [False, False, False]

    def test_a_class_kept_apart_from_a_later_row(self):
        """A later remnant joins no nebula that a catalogue holds which keeps
        remnants apart."""
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.1, "class": NEBULA},
                {
                    "id": "b",
                    "ra": 20,
                    "radius": 0.1,
                    "names": ["NGC 1918"],
                    "class": NEBULA,
                },
            ],
            frozenset({REMNANT}),
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "snr", "ra": 10, "radius": 0.1, "class": REMNANT},
                {
                    "id": "named",
                    "ra": 20,
                    "radius": 0.1,
                    "names": ["NGC 1918"],
                    "class": REMNANT,
                },
                {"id": "h2", "ra": 10, "radius": 0.1},
            ],
        )
        assert found.how.tolist() == [NEW, NEW, POSITION]
        assert found.conflict.tolist() == [False, False, False]

    def test_a_nebula_kept_apart_is_no_candidate_of_a_name(self):
        """A remnant whose names reach a remnant and a nebula kept apart from
        remnants joins the remnant."""
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {
                    "id": "snr",
                    "ra": 10,
                    "radius": 0.1,
                    "names": ["MCSNR J0518-6939"],
                    "class": REMNANT,
                }
            ],
        )
        match(
            matcher,
            SECOND,
            [
                {
                    "id": "n120",
                    "ra": 10.05,
                    "radius": 0.1,
                    "names": ["NGC 1918"],
                    "class": NEBULA,
                }
            ],
            frozenset({REMNANT}),
        )
        found = match(
            matcher,
            THIRD,
            [
                {
                    "id": "ngc1918",
                    "ra": 10,
                    "names": ["NGC 1918", "MCSNR J0518-6939"],
                    "class": REMNANT,
                }
            ],
        )
        assert found.how.tolist() == [NAME]
        assert found.claims[0] == (*FIRST, "snr")
        assert not found.conflict.any()


class TestNames:
    """A name or SIMBAD object shared with one nebula matches it."""

    def test_a_name_in_another_spelling(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "names": ["Sh 2-17"]}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 10.1, "names": ["SH  2-17"]}])
        assert found.how.tolist() == [NAME]

    def test_a_simbad_object(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "oid": 7}])
        found = match(
            matcher, SECOND, [{"id": "b", "ra": 10, "oid": 7, "class": NEBULA}]
        )
        assert found.how.tolist() == [NAME]
        assert not found.foreign_oid.any()

    def test_a_name_joins_two_classes_of_light_not_a_cloud(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "pn", "ra": 10, "names": ["Sh 2-216"], "class": PLANETARY},
                {"id": "pn2", "ra": 50, "names": ["LDN 42"], "class": PLANETARY},
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "216", "ra": 10, "radius": 0.5, "names": ["Sh 2-216"]},
                {
                    "id": "42",
                    "ra": 50,
                    "radius": 0.1,
                    "names": ["LDN 42"],
                    "class": DARK,
                },
            ],
        )
        assert found.how.tolist() == [NAME, NEW]
        assert found.conflict.tolist() == [False, True]

    def test_a_name_far_away_is_another_nebula(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.1, "names": ["X 1"]}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 30, "names": ["X 1"]}])
        assert found.how.tolist() == [NEW]
        assert found.conflict.tolist() == [True]

    def test_names_that_reach_two_nebulae(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]},
                {"id": "b", "ra": 40, "radius": 0.5, "names": ["B"]},
            ],
        )
        found = match(
            matcher, SECOND, [{"id": "c", "ra": 10, "radius": 0.5, "names": ["A", "B"]}]
        )
        assert found.conflict.tolist() == [True]
        assert found.how.tolist() == [POSITION]

    def test_the_row_named_first_wins(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]}])
        found = match(
            matcher,
            SECOND,
            [
                {"id": "other", "ra": 10, "radius": 0.5, "names": ["Other", "A"]},
                {"id": "own", "ra": 10.2, "radius": 0.5, "names": ["A"]},
            ],
        )
        assert found.how.tolist() == [NEW, NAME]

    def test_a_far_row_of_the_same_simbad_object_links_nothing(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.1, "oid": 7}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 30, "oid": 7}])
        assert found.how.tolist() == [NEW]
        assert found.foreign_oid.tolist() == [True]

    def test_a_dropped_link_gives_no_key(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.1, "oid": 7}])
        match(matcher, SECOND, [{"id": "b", "ra": 30, "oid": 7}])
        found = match(matcher, THIRD, [{"id": "c", "ra": 10.05, "oid": 7}])
        assert found.how.tolist() == [NAME]
        assert found.conflict.tolist() == [False]
        assert found.foreign_oid.tolist() == [False]


class TestParts:
    """A part's name makes a nebula of its own under its whole."""

    def test_a_part_and_its_whole(self):
        matcher = NebulaMatcher(PARTS)
        match(
            matcher,
            FIRST,
            [
                {
                    "id": "loop",
                    "ra": 312.75,
                    "dec": 30.67,
                    "radius": 1.9,
                    "names": ["Cygnus Loop"],
                }
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                # The whole under a part's name, by its size and centre.
                {
                    "id": "191",
                    "ra": 312.8,
                    "dec": 30.7,
                    "radius": 1.5,
                    "names": ["NGC 6960"],
                    "class": NEBULA,
                    "oid": 9,
                },
            ],
        )
        assert found.how.tolist() == [POSITION]
        # The part's SIMBAD object stays off the whole.
        assert found.foreign_oid.tolist() == [True]
        found = match(
            matcher,
            THIRD,
            [
                {
                    "id": "182a",
                    "ra": 311.4,
                    "dec": 30.7,
                    "names": ["NGC 6960"],
                    "class": NEBULA,
                    "oid": 9,
                }
            ],
        )
        assert found.how.tolist() == [NEW]
        assert found.foreign_oid.tolist() == [False]
        assert matcher.part_links()[0] == ((*THIRD, "182a"), (*FIRST, "loop"))

    def test_a_later_row_of_the_part_joins_it(self):
        matcher = NebulaMatcher(PARTS)
        match(
            matcher,
            FIRST,
            [
                {
                    "id": "rosette",
                    "ra": 98,
                    "dec": 5,
                    "radius": 0.8,
                    "names": ["Rosette"],
                }
            ],
        )
        match(
            matcher,
            SECOND,
            [
                {
                    "id": "76a",
                    "ra": 97.6,
                    "dec": 5,
                    "names": ["NGC 2238"],
                    "class": NEBULA,
                }
            ],
        )
        found = match(
            matcher,
            THIRD,
            [
                {
                    "id": "x",
                    "ra": 97.6,
                    "dec": 5,
                    "names": ["NGC  2238"],
                    "class": NEBULA,
                }
            ],
        )
        assert found.how.tolist() == [NAME]
        assert found.claims[0] == (*SECOND, "76a")

    def test_a_row_with_a_part_name_matches_its_other_names(self):
        matcher = NebulaMatcher(PARTS)
        match(
            matcher,
            FIRST,
            [
                {
                    "id": "rosette",
                    "ra": 98,
                    "dec": 5,
                    "radius": 0.8,
                    "names": ["Rosette"],
                }
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                {
                    "id": "x",
                    "ra": 98,
                    "dec": 5,
                    "radius": 0.1,
                    "names": ["Rosette", "NGC 2238"],
                    "oid": 5,
                }
            ],
        )
        assert found.how.tolist() == [NAME]
        assert found.foreign_oid.tolist() == [True]
        assert matcher.part_links() == []


class TestClaims:
    """A row joins the nebula whose id it claims."""

    def test_a_claim_joins_wherever_the_nebula_is(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "class": REFLECTION}])
        found = match(matcher, SECOND, [{"id": "b", "ra": 40, "claim": (*FIRST, "a")}])
        assert found.how.tolist() == [CLAIM]
        assert found.claims[0] == (*FIRST, "a")

    def test_a_name_of_another_nebula_stays_with_it(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "class": REFLECTION},
                {"id": "b", "ra": 10.2, "names": ["IC 405"]},
            ],
        )
        match(
            matcher,
            SECOND,
            [
                {
                    "id": "c",
                    "ra": 10,
                    "names": ["IC 405", "DG 1"],
                    "claim": (*FIRST, "a"),
                }
            ],
        )
        found = match(
            matcher,
            THIRD,
            [
                {"id": "d", "ra": 10.1, "names": ["IC 405"]},
                {"id": "e", "ra": 10.1, "names": ["DG 1"]},
            ],
        )
        assert found.how.tolist() == [NAME, NAME]
        assert found.claims == [(*FIRST, "b"), (*FIRST, "a")]


class TestClaiming:
    """A row that may not mint, and a row of a claiming catalogue that
    another row's nebula holds, holds no nebula."""

    def test_a_row_that_may_not_mint_is_left(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5}])
        found = match(
            matcher,
            SECOND,
            [
                {"id": "near", "ra": 10, "radius": 0.5, "mint": False},
                {"id": "alone", "ra": 50, "radius": 0.5, "mint": False},
            ],
        )
        assert found.how.tolist() == [POSITION, LEFT]
        assert found.claims == [(*FIRST, "a"), None]
        assert found.nebula.tolist() == [0, -1]
        assert len(matcher) == 1
        later = match(matcher, THIRD, [{"id": "b", "ra": 50, "radius": 0.5}])
        assert later.how.tolist() == [NEW]

    def test_a_nebula_holds_one_row_of_a_catalogue_over_calls(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]}])
        match(matcher, SECOND, [{"id": "x", "ra": 10, "radius": 0.5}])
        found = match(
            matcher,
            SECOND,
            [
                {"id": "y", "ra": 10.2, "radius": 0.5, "names": ["A"]},
                {"id": "z", "ra": 10, "radius": 0.5},
            ],
        )
        assert found.how.tolist() == [NEW, NEW]
        assert "holds a row of the catalogue" in found.lines[0]

    def test_a_claiming_row_that_another_nebula_holds_is_left(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]},
                {"id": "b", "ra": 10.2, "radius": 0.5, "names": ["A"]},
                {"id": "c", "ra": 20, "radius": 0.5},
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                # Its name reaches two nebulae, and its point is near neither.
                {"id": "two", "ra": 15, "radius": 0.1, "names": ["A"]},
                {"id": "first", "ra": 20, "radius": 0.5},
                # At the nebula that "first" takes.
                {"id": "second", "ra": 20.1, "radius": 0.4},
                {"id": "alone", "ra": 40, "radius": 0.5},
            ],
            claiming=True,
        )
        assert found.how.tolist() == [LEFT, POSITION, LEFT, NEW]

    def test_a_claiming_row_whose_names_reach_two_nebulae_takes_no_third(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]},
                {"id": "b", "ra": 30, "radius": 0.5, "names": ["A"]},
                {"id": "c", "ra": 20, "radius": 0.5},
                {"id": "d", "ra": 50, "radius": 0.5, "names": ["D"]},
                {"id": "e", "ra": 50.1, "radius": 0.5, "names": ["D"]},
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "third", "ra": 20, "radius": 0.5, "names": ["A"]},
                {"id": "own", "ra": 50, "radius": 0.5, "names": ["D"]},
            ],
            claiming=True,
        )
        assert found.how.tolist() == [LEFT, POSITION]
        assert found.claims == [None, (*FIRST, "d")]

    def test_a_claiming_row_leaves_the_names_of_another_nebula_to_it(self):
        matcher = NebulaMatcher()
        match(matcher, FIRST, [{"id": "a", "ra": 10, "radius": 0.5, "names": ["A"]}])
        found = match(
            matcher,
            SECOND,
            [{"id": "n", "ra": 40, "radius": 0.5, "names": ["N", "A"]}],
            claiming=True,
        )
        # "A" is elsewhere: another nebula of the same name.
        assert found.how.tolist() == [NEW]
        later = match(matcher, THIRD, [{"id": "t", "ra": 10.1, "names": ["A"]}])
        assert later.how.tolist() == [NAME]
        assert later.claims == [(*FIRST, "a")]

    def test_a_name_that_two_rows_give_to_two_nebulae_names_neither(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.5},
                {"id": "b", "ra": 20, "radius": 0.5},
            ],
        )
        found = match(
            matcher,
            SECOND,
            [
                {"id": "x", "ra": 10, "radius": 0.5, "names": ["X", "Veil"]},
                {"id": "y", "ra": 20, "radius": 0.5, "names": ["Y", "Veil"]},
            ],
            claiming=True,
        )
        assert found.how.tolist() == [POSITION, POSITION]
        later = match(matcher, THIRD, [{"id": "t", "ra": 15, "names": ["Veil"]}])
        assert later.how.tolist() == [NEW]

    def test_a_name_that_two_rows_give_names_the_nebula_that_holds_both(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.6},
                {"id": "b", "ra": 10.4, "radius": 0.1},
            ],
        )
        match(
            matcher,
            SECOND,
            [
                {"id": "x", "ra": 10, "radius": 0.6, "names": ["X", "Veil"]},
                {"id": "y", "ra": 10.4, "radius": 0.1, "names": ["Y", "Veil"]},
            ],
            claiming=True,
        )
        assert dict(matcher.named({HII})) == {
            (*FIRST, "a"): ["VEIL", "X"],
            (*FIRST, "b"): ["Y"],
        }

    def test_a_name_that_two_parts_give_names_their_whole(self):
        matcher = NebulaMatcher({"P": "W", "Q": "W"})
        match(matcher, FIRST, [{"id": "w", "ra": 10, "radius": 1.0, "names": ["W"]}])
        match(
            matcher,
            SECOND,
            [
                {"id": "p", "ra": 9.5, "radius": 0.1, "names": ["P"]},
                {"id": "q", "ra": 10.5, "radius": 0.1, "names": ["Q"]},
            ],
        )
        match(
            matcher,
            THIRD,
            [
                {"id": "P", "ra": 9.5, "names": ["P", "Arc"], "common": {"Arc": 0}},
                {"id": "Q", "ra": 10.5, "names": ["Q", "Arc"], "common": {"Arc": 0}},
            ],
            claiming=True,
        )
        assert dict(matcher.named({HII})) == {
            (*FIRST, "w"): ["W", "ARC"],
            (*SECOND, "p"): [],
            (*SECOND, "q"): [],
        }

    def test_a_part_rows_common_name_that_its_whole_links_names_the_whole(self):
        matcher = NebulaMatcher(PARTS)
        whole = {"ra": 98.0, "dec": 4.9, "radius": 0.9}
        match(matcher, FIRST, [{"id": "w", **whole, "names": ["Rosette"], "oid": 7}])
        match(
            matcher,
            SECOND,
            [{"id": "76a", "ra": 97.65, "dec": 5.05, "names": ["NGC 2238"]}],
        )
        found = match(
            matcher,
            THIRD,
            [
                {"id": "NGC 2238", "ra": 97.67, "dec": 5.01, "radius": 0.6}
                | {"names": ["NGC 2238", "Rosette Nebula", "Ring"]}
                | {"common": {"Rosette Nebula": 7, "Ring": 0}}
            ],
            claiming=True,
        )
        assert found.claims == [(*SECOND, "76a")]
        named = dict(matcher.named({HII}))
        assert named[(*FIRST, "w")] == ["ROSETTE", "ROSETTENEBULA"]
        assert named[(*SECOND, "76a")] == ["RING"]

    def test_a_name_stays_on_the_nebula_whose_row_gives_it_as_a_common_name(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.5},
                {"id": "b", "ra": 20, "radius": 0.5},
            ],
        )
        match(
            matcher,
            SECOND,
            [
                {"id": "x", "ra": 10, "radius": 0.5, "names": ["X", "LBN 1"]},
                {"id": "y", "ra": 20, "radius": 0.5, "names": ["Y", "Lagoon"]}
                | {"common": {"Lagoon": 0}},
                {"id": "z", "ra": 30, "radius": 0.5, "names": ["Z", "Lagoon", "LBN 1"]},
            ],
            claiming=True,
        )
        # Only y gives "Lagoon" as a common name; no row so gives "LBN 1".
        assert dict(matcher.named({HII})) == {
            (*FIRST, "a"): ["X"],
            (*FIRST, "b"): ["LAGOON", "Y"],
            (*SECOND, "z"): ["Z"],
        }

    def test_a_part_row_gives_its_part_its_common_names(self):
        matcher = NebulaMatcher(PARTS)
        loop = {"ra": 312.75, "dec": 30.67, "radius": 1.5}
        match(
            matcher,
            FIRST,
            [{"id": "loop", **loop, "names": ["Cygnus Loop", "LBN 191"]}],
        )
        match(
            matcher,
            SECOND,
            [{"id": "182a", "ra": 311.4, "dec": 30.7, "names": ["NGC 6960"]}],
        )
        found = match(
            matcher,
            THIRD,
            [
                {"id": "NGC 6960", **loop, "names": ["NGC 6960", "LBN 191", "Veil"]}
                | {"common": {"Veil": 0}}
            ],
            claiming=True,
        )
        assert found.claims == [(*SECOND, "182a")]
        assert dict(matcher.named({HII}))[(*SECOND, "182a")] == ["VEIL"]

    def test_a_part_that_a_call_names_never_takes_its_whole(self):
        matcher = NebulaMatcher()
        match(
            matcher,
            FIRST,
            [
                {"id": "a", "ra": 10, "radius": 0.1, "names": ["W", "S"]},
                {"id": "b", "ra": 20, "radius": 0.1, "names": ["R"]},
                {"id": "c", "ra": 40, "radius": 0.1},
            ],
        )
        match(matcher, SECOND, [{"id": "W", "ra": 10, "radius": 0.02, "names": ["W"]}])
        found = match(
            matcher,
            SECOND,
            [
                # On the whole's nebula; off it; named by a catalogue before;
                # named on the whole's nebula, at a free one.
                {"id": "P", "ra": 10.01, "radius": 0.1, "names": ["P"]},
                {"id": "Q", "ra": 30, "radius": 0.1, "names": ["Q"]},
                {"id": "R", "ra": 20.05, "names": ["R"]},
                {"id": "S", "ra": 40, "radius": 0.1, "names": ["S"]},
            ],
            claiming=True,
            parts={name: "W" for name in "PQRS"},
        )
        assert found.how.tolist() == [LEFT, NEW, NAME, LEFT]
        assert found.claims[2] == (*FIRST, "b")
        assert [(p[2], w[2]) for p, w in matcher.part_links()] == [("Q", "a")]
        later = match(matcher, THIRD, [{"id": "t", "ra": 30.05, "names": ["Q"]}])
        assert later.how.tolist() == [NAME]
        assert later.claims == [(*SECOND, "Q")]

    def test_a_left_row_makes_no_link_foreign(self):
        matcher = NebulaMatcher()
        found = match(
            matcher,
            FIRST,
            [
                {"id": "left", "ra": 60, "oid": 8, "mint": False},
                {"id": "new", "ra": 80, "oid": 8},
            ],
        )
        assert found.how.tolist() == [LEFT, NEW]
        assert found.foreign_oid.tolist() == [False, False]


def test_a_row_of_a_class_of_light_pairs_with_its_own_class_first():
    matcher = NebulaMatcher()
    match(
        matcher,
        FIRST,
        [
            {"id": "generic", "ra": 10, "radius": 0.5, "class": NEBULA},
            {"id": "remnant", "ra": 10.1, "radius": 0.3, "class": REMNANT},
        ],
    )
    found = match(
        matcher, SECOND, [{"id": "r", "ra": 10, "radius": 0.4, "class": REMNANT}]
    )
    assert found.claims == [(*FIRST, "remnant")]


def test_the_class_preference_ranks_only_a_rows_own_candidates():
    matcher = NebulaMatcher()
    match(
        matcher,
        FIRST,
        [
            {"id": "h2", "ra": 10, "radius": 0.5},
            {"id": "generic", "ra": 10.05, "radius": 0.5, "class": NEBULA},
            {"id": "alone", "ra": 40, "radius": 0.5, "class": NEBULA},
        ],
    )
    found = match(
        matcher,
        SECOND,
        [
            {"id": "on", "ra": 10, "radius": 0.5},
            # Its own class went to "on": it takes the generic nebula.
            {"id": "next", "ra": 10.02, "radius": 0.5},
            # The nearer row takes the generic nebula, whatever its class.
            {"id": "near", "ra": 40, "radius": 0.5},
            {"id": "off", "ra": 40.3, "radius": 0.5, "class": NEBULA},
        ],
    )
    assert [c[2] if c else None for c in found.claims] == [
        "h2",
        "generic",
        "alone",
        None,
    ]


def test_the_inventory_holds_the_big_bright_nebulae():
    matcher = NebulaMatcher()
    match(
        matcher,
        FIRST,
        [
            {"id": "loop", "ra": 10, "radius": 10.0, "names": ["Barnard's Loop"]},
            {"id": "vela", "ra": 60, "radius": 2.1, "class": REMNANT},
            {"id": "small", "ra": 90, "radius": 0.5},
            {"id": "cloud", "ra": 120, "radius": 4.0, "class": MOLECULAR},
        ],
    )
    found = matcher.inventory()
    assert [big.first[2] for big in found] == ["loop", "vela"]
    assert found[0].name == "Barnard's Loop"
