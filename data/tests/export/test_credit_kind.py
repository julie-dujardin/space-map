from collections import Counter

import pytest

from space_map_data.emission import credits as emission
from space_map_data.export import dust
from space_map_data.export.credit_kind import CATALOGUE, KINDS, PAPER, classified
from space_map_data.export.extrasolar import build, planets, skycultures
from space_map_data.export.groups import sky_pages
from space_map_data.extrasolar.interiors import table as interiors
from space_map_data.galaxy.credits import WORKS, work_credits


def _credit(name: str, **fields) -> dict:
    return {"name": name, "organisation": "o", "source": "s", **fields}


class TestClassified:
    """The refusal that every stored export applies to its credits."""

    def test_passes_the_classified_credits_as_a_list(self):
        credits = (_credit("a", kind=CATALOGUE), _credit("b", kind=PAPER))
        assert classified(credits) == list(credits)

    @pytest.mark.parametrize("fields", [{}, {"kind": None}, {"kind": "dataset"}])
    def test_refuses_a_credit_with_no_known_kind(self, fields):
        with pytest.raises(ValueError, match="'unclassified'"):
            classified(
                [_credit("a", kind=CATALOGUE), _credit("unclassified", **fields)]
            )


def _all_route_works() -> list[dict]:
    """The credits of the Interior table when every route is used."""
    counts = Counter({f"tier {interiors.FITTED_TIERS[0]}": 1})
    for route in interiors.ROUTE_WORKS:
        for name in interiors.surface.SOURCES:
            counts[interiors.surface.count_key(name, route)] = 1
    return interiors.credits(counts)


class TestEveryCreditIsClassified:
    """Each credit states what it is where the code defines it."""

    @pytest.mark.parametrize(
        "credits",
        [
            pytest.param(build.CREDITS, id="extrasolar"),
            pytest.param(planets.CREDITS, id="planets"),
            pytest.param(_all_route_works(), id="interior"),
            pytest.param(skycultures.CREDITS, id="sky cultures"),
            pytest.param([sky_pages.TEXT_TRANSLATORS], id="culture text"),
            pytest.param(dust.SOURCES.values(), id="dust"),
            pytest.param(work_credits(WORKS), id="galaxy model"),
            pytest.param(emission.credits(), id="emission"),
        ],
    )
    def test_every_credit_has_a_kind(self, credits):
        assert all(credit["kind"] in KINDS for credit in credits)

    def test_a_culture_is_a_catalogue(self):
        record = {
            "name": "Maya",
            "dataset": "bucur",
            "licence": {"parts": [{"licence": "CC BY 4.0", "applies_to": "all"}]},
            "source": {"commit": "abc", "path": "maya.json"},
        }
        assert skycultures.culture_credit(record)["kind"] == CATALOGUE

    def test_a_catalogue_that_a_paper_publishes_is_a_catalogue(self):
        kinds = {credit["name"]: credit["kind"] for credit in build.CREDITS}
        assert kinds["Heraklion Extragalactic Catalogue (HECATE)"] == CATALOGUE
        assert kinds["General Catalogue of Variable Stars, GCVS 5.1"] == CATALOGUE
        assert kinds["Local Volume Database v1.1.1"] == CATALOGUE

    def test_relations_models_and_measurements_are_papers(self):
        kinds = {credit["name"]: credit["kind"] for credit in build.CREDITS}
        assert kinds["YMW16 Galactic free-electron model"] == PAPER
        assert kinds["Distance to the Large Magellanic Cloud"] == PAPER
        assert kinds["Published papers"] == PAPER
        mist, *routes = _all_route_works()
        assert mist == interiors.MIST_CREDIT and mist["kind"] == CATALOGUE
        assert {c["kind"] for c in routes} == {PAPER}
