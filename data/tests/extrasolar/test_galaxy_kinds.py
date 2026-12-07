"""Tests for the galaxy families of the Metadata tiles."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.galaxies import families as rules
from space_map_data.extrasolar import ids
from space_map_data.extrasolar.galaxies import kinds
from space_map_data.extrasolar.tables import (
    BASS_DR2,
    BUTA_2015,
    DESIVAST,
    FERMI_4LAC,
    GALAXY_GROUP_TABLE,
    GALAXY_LITERATURE,
    GALAXY_ZOO_DESI,
    HECATE,
    LVDB,
    LVG,
    NAIR_ABRAHAM_2010,
    REDSHIFT,
    REDSHIFT_TABLE,
    THREE_CRR,
)

GALAXY = ids.encode(5, REDSHIFT_TABLE, 100)
GROUP = ids.encode(5, GALAXY_GROUP_TABLE, 100)


def names(mask) -> set[str]:
    return {f for f in rules.FAMILIES if int(mask) & int(kinds.BIT[f])}


def rows(*galaxies: dict) -> pa.Table:
    """Redshift rows with only the columns that the rules read."""
    schema = REDSHIFT.schema
    columns = [name for name in kinds.COLUMNS if name != "id"]
    return pa.table(
        {
            "id": pa.array(range(1, len(galaxies) + 1), pa.int64()),
            **{
                name: pa.array([g.get(name) for g in galaxies], schema.field(name).type)
                for name in columns
            },
        }
    )


def classify(*galaxies: dict, parents: list[int] | None = None):
    parent_ids = np.array(parents or [0] * len(galaxies), np.int64)
    published, estimated = kinds.masks(rows(*galaxies), parent_ids)
    return [names(m) for m in published], [names(m) for m in estimated]


def typed(kind: str, source: str = HECATE, **values) -> dict:
    return {"morphological_type": kind, "morphology_source": source, **values}


class TestShapes:
    """A Hubble type of any source, and an LVG dwarf class, give the shape."""

    @pytest.mark.parametrize(
        ("galaxy", "expected"),
        [
            (typed("E"), {"elliptical"}),
            (typed("E+"), {"elliptical"}),
            (typed("S0-"), {"lenticular"}),
            (typed("S0/a"), {"lenticular"}),
            (typed("Sbc"), {"spiral"}),
            (typed("Sm"), {"spiral"}),
            (typed("Im"), {"irregular"}),
            (typed("SA(s)c", GALAXY_LITERATURE), {"spiral"}),
            (typed("Im", LVG), {"irregular", "dwarf"}),
            (typed("Ir", LVG), {"irregular", "dwarf-irregular", "dwarf"}),
            (typed("Irr", LVG), {"irregular", "dwarf-irregular", "dwarf"}),
            (typed("Sph", LVG), {"dwarf-spheroidal", "dwarf"}),
            (typed("dSph", LVG), {"dwarf-spheroidal", "dwarf"}),
            (typed("dE", LVG), {"elliptical", "dwarf-elliptical", "dwarf"}),
            (typed("dEn", LVG), {"elliptical", "dwarf-elliptical", "dwarf"}),
            (typed("BCD", LVG), {"blue-compact-dwarf", "dwarf"}),
            (typed("Tr", LVG), {"transition-dwarf", "dwarf"}),
            (typed("dS0em", LVG), {"lenticular", "dwarf"}),
            (typed("S0em", LVG), {"lenticular"}),
            (typed("Sm", LVG), {"spiral"}),
            ({}, set()),
        ],
    )
    def test_types(self, galaxy, expected):
        assert classify(galaxy) == ([expected], [set()])


class TestBars:
    """A bar makes a spiral a barred spiral and a lenticular a barred
    lenticular. A published `bar` value wins. A full type that states a
    family gives the bar where `bar` is null or an estimate."""

    @pytest.mark.parametrize(
        ("galaxy", "expected"),
        [
            (typed("Sbc", bar=True, bar_source=BUTA_2015), {"spiral", "barred-spiral"}),
            (typed("Sbc", bar=False, bar_source=BUTA_2015), {"spiral"}),
            (
                typed("S0", bar=True, bar_source=NAIR_ABRAHAM_2010),
                {"lenticular", "barred-lenticular"},
            ),
            (typed("E", bar=True, bar_source=BUTA_2015), {"elliptical"}),
            (typed("Im", bar=True, bar_source=BUTA_2015), {"irregular"}),
            ({"bar": True, "bar_source": BUTA_2015}, set()),
            (typed("SAB(rs)bc", GALAXY_LITERATURE), {"spiral", "barred-spiral"}),
            (typed("SB0", GALAXY_LITERATURE), {"lenticular", "barred-lenticular"}),
            (
                typed("SB(s)b", GALAXY_LITERATURE, bar=False, bar_source=BUTA_2015),
                {"spiral"},
            ),
            (typed("IB(s)m", GALAXY_LITERATURE), {"irregular"}),
            (
                typed(
                    "SA(s)b", GALAXY_LITERATURE, bar=True, bar_source=GALAXY_ZOO_DESI
                ),
                {"spiral"},
            ),
            (
                typed(
                    "SB(s)b", GALAXY_LITERATURE, bar=False, bar_source=GALAXY_ZOO_DESI
                ),
                {"spiral", "barred-spiral"},
            ),
        ],
    )
    def test_bars(self, galaxy, expected):
        assert classify(galaxy) == ([expected], [set()])

    def test_a_vote_bar_is_an_estimate(self):
        galaxy = typed("Sbc", bar=True, bar_source=GALAXY_ZOO_DESI)
        assert classify(galaxy) == ([{"spiral"}], [{"barred-spiral"}])

    def test_an_estimated_type_leaves_a_vote_bar(self, monkeypatch):
        estimated = frozenset({GALAXY_LITERATURE, GALAXY_ZOO_DESI})
        monkeypatch.setattr(kinds, "ESTIMATED_SOURCES", estimated)
        galaxy = typed(
            "SA(s)b", GALAXY_LITERATURE, bar=True, bar_source=GALAXY_ZOO_DESI
        )
        assert classify(galaxy) == ([set()], [{"spiral", "barred-spiral"}])


class TestFlags:
    """The ring, interaction and void flags give their family when true."""

    @pytest.mark.parametrize(
        ("galaxy", "expected"),
        [
            ({"ring": True, "ring_source": BUTA_2015}, {"ring"}),
            ({"ring": False, "ring_source": BUTA_2015}, set()),
            (
                {"interacting": True, "interaction_source": NAIR_ABRAHAM_2010},
                {"interacting"},
            ),
            ({"in_void": True, "void_source": DESIVAST}, {"void"}),
            ({"in_void": False, "void_source": DESIVAST}, set()),
        ],
    )
    def test_flags(self, galaxy, expected):
        assert classify(galaxy) == ([expected], [set()])

    def test_a_merger_vote_is_an_estimate(self):
        galaxy = {"interacting": True, "interaction_source": GALAXY_ZOO_DESI}
        assert classify(galaxy) == ([set()], [{"interacting"}])


class TestNuclei:
    """The activity and radio classes give the active families."""

    @pytest.mark.parametrize(
        ("galaxy", "expected"),
        [
            ({"activity_class": "seyfert-1.9"}, {"seyfert", "active"}),
            ({"activity_class": "seyfert"}, {"seyfert", "active"}),
            ({"activity_class": "liner"}, {"liner", "active"}),
            ({"radio_class": "fr-i"}, {"radio", "active"}),
            ({"radio_class": "fr-ii"}, {"radio", "active"}),
            ({"radio_class": "radio-galaxy"}, {"radio", "active"}),
            ({"radio_class": "bl-lac"}, {"bl-lac", "blazar", "active"}),
            (
                {"radio_class": "fsrq"},
                {"flat-spectrum-radio-quasar", "blazar", "active"},
            ),
            ({"radio_class": "blazar"}, {"blazar", "active"}),
            (
                {"activity_class": "seyfert-1", "radio_class": "bl-lac"},
                {"seyfert", "bl-lac", "blazar", "active"},
            ),
        ],
    )
    def test_classes(self, galaxy, expected):
        sources = {"activity_source": BASS_DR2, "radio_source": FERMI_4LAC}
        assert classify({**sources, **galaxy}) == ([expected], [set()])

    def test_an_unknown_class_is_refused(self):
        with pytest.raises(KeyError, match="quasar"):
            classify({"radio_class": "quasar", "radio_source": THREE_CRR})


class TestLocalVolume:
    """An LVDB dwarf is a dwarf. One fainter than M_V = −7.7 is ultra-faint,
    unless its LVG class is irregular or transition."""

    @pytest.mark.parametrize(
        ("absolute_v", "expected"),
        [
            (-5.0, {"ultra-faint-dwarf", "dwarf-spheroidal", "dwarf"}),
            (-7.7, {"dwarf"}),
            (-9.0, {"dwarf"}),
            (None, {"dwarf"}),
        ],
    )
    def test_dwarfs(self, absolute_v, expected):
        galaxy = {
            "dwarf_sample": "dwarf_mw",
            "absolute_v_mag": absolute_v,
            "local_volume_source": LVDB,
        }
        assert classify(galaxy) == ([expected], [set()])

    @pytest.mark.parametrize(
        ("kind", "source", "expected"),
        [
            ("Ir", LVG, {"irregular", "dwarf-irregular", "dwarf"}),
            ("Im", LVG, {"irregular", "dwarf"}),
            ("Tr", LVG, {"transition-dwarf", "dwarf"}),
            ("Sph", LVG, {"ultra-faint-dwarf", "dwarf-spheroidal", "dwarf"}),
            (
                "Im",
                HECATE,
                {"irregular", "ultra-faint-dwarf", "dwarf-spheroidal", "dwarf"},
            ),
        ],
    )
    def test_an_irregular_or_transition_class_is_not_ultra_faint(
        self, kind, source, expected
    ):
        galaxy = typed(
            kind,
            source,
            dwarf_sample="dwarf_local_field",
            absolute_v_mag=-6.0,
            local_volume_source=LVDB,
        )
        assert classify(galaxy) == ([expected], [set()])


class TestSatellites:
    """A galaxy whose Metadata parent is a galaxy is a satellite."""

    def test_by_parent(self):
        published, _ = classify({}, {}, {}, parents=[GALAXY, GROUP, 0])
        assert published == [{"satellite"}, set(), set()]


class TestEvidence:
    """A family that reads an estimate is estimated. A published family is
    in one mask only, and a parent is published when a child is."""

    def test_a_published_parent_stays_out_of_the_estimates(self):
        galaxy = typed(
            "Sbc",
            bar=True,
            bar_source=GALAXY_ZOO_DESI,
            interacting=True,
            interaction_source=GALAXY_ZOO_DESI,
        )
        published, estimated = classify(galaxy)
        assert published == [{"spiral"}]
        assert estimated == [{"barred-spiral", "interacting"}]

    def test_an_estimated_family_brings_its_parents(self, monkeypatch):
        monkeypatch.setattr(kinds, "ESTIMATED_SOURCES", frozenset({FERMI_4LAC}))
        galaxy = {"radio_class": "bl-lac", "radio_source": FERMI_4LAC}
        assert classify(galaxy) == ([set()], [{"bl-lac", "blazar", "active"}])

    def test_a_bar_of_the_type_has_the_evidence_of_the_type(self, monkeypatch):
        estimated = frozenset({GALAXY_LITERATURE})
        monkeypatch.setattr(kinds, "ESTIMATED_SOURCES", estimated)
        galaxy = typed("SBb", GALAXY_LITERATURE)
        assert classify(galaxy) == ([set()], [{"spiral", "barred-spiral"}])


class TestMasks:
    """The closure, the counts and the order of the bits."""

    def test_the_row_kinds_follow_the_pages(self):
        pages = len(rules.GALAXY_FAMILY_PAGES)
        assert rules.FAMILIES[:pages] == tuple(rules.GALAXY_FAMILY_PAGES)
        assert set(rules.FAMILIES[pages:]) == set(rules.ROW_KINDS)

    def test_the_closure_is_transitive(self):
        mask = np.array([kinds.BIT["ultra-faint-dwarf"]], np.uint64)
        assert names(kinds.closure(mask)[0]) == {
            "ultra-faint-dwarf",
            "dwarf-spheroidal",
            "dwarf",
        }

    def test_counts(self):
        masks = kinds.closure(
            np.array([kinds.BIT["bl-lac"], kinds.BIT["radio"], kinds.NONE], np.uint64)
        )
        found = dict(zip(rules.FAMILIES, kinds.counts(masks).tolist(), strict=True))
        assert (found["active"], found["blazar"], found["bl-lac"]) == (2, 1, 1)
        assert found["radio"] == 1
        assert sum(found.values()) == 5

    def test_every_parent_is_a_family(self):
        for family, parents in rules.PARENTS.items():
            assert {family, *parents} <= set(rules.FAMILIES)

    def test_an_empty_table(self):
        published, estimated = kinds.masks(rows(), np.zeros(0, np.int64))
        assert published.shape == estimated.shape == (0,)
