"""The Wikipedia links of the kind pages' value charts."""

from typing import ClassVar, cast

from space_map_data.constants.planets.wikidata import VALUE_CHART_PAGES
from space_map_data.export.groups.bundles import _value_chart_refs
from space_map_data.export.groups.distributions import (
    CHARTS,
    OTHER,
    WHITE_DWARF_CLASSES,
)
from space_map_data.export.wikidata import WikidataEntity, WikidataEntityCache


class _Cache:
    """Two items: the methods overview, with a French article, and Doppler
    spectroscopy, with none in French."""

    ENTITIES: ClassVar[dict[str, WikidataEntity]] = {
        "Q591022": WikidataEntity(
            labels={"fr": "méthodes de détection des exoplanètes"},
            descriptions={},
            aliases={},
            claims={},
            sitelinks={"fr": "Méthodes de détection des exoplanètes"},
        ),
        "Q2273386": WikidataEntity(
            labels={"fr": "spectroscopie Doppler"},
            descriptions={},
            aliases={},
            claims={},
            sitelinks={},
        ),
    }

    def get_referenced(self, qid: str | None) -> WikidataEntity | None:
        return self.ENTITIES.get(qid or "")


CACHE = cast(WikidataEntityCache, _Cache())


def test_a_chart_links_its_title_and_the_labels_with_an_article():
    charts = [
        {
            "key": "planet_discovery_method",
            "labels": ["radial velocity", "other"],
            "counts": [3, 1],
        },
        {"key": "white_dwarf_mass", "edges": [0.5, 1.0], "counts": [2]},
    ]
    refs = _value_chart_refs(charts, "fr", CACHE)
    assert list(refs) == ["planet_discovery_method"]
    assert list(refs["planet_discovery_method"]) == [""]
    assert refs["planet_discovery_method"][""]["wikipedia"].startswith(
        "https://fr.wikipedia.org/wiki/"
    )


def test_no_ref_in_a_locale_with_no_article():
    charts = [{"key": "planet_discovery_method", "labels": ["transit"], "counts": [1]}]
    assert _value_chart_refs(charts, "ja", CACHE) == {}


def test_each_linked_label_is_a_label_of_its_chart():
    labels = {c.measure.key: c.measure.labels for c in CHARTS}
    labels["white_dwarf_class"] = (*WHITE_DWARF_CLASSES, OTHER)
    for key, pages in VALUE_CHART_PAGES.items():
        # The methods are the catalogues' own words, not a fixed set.
        known = labels[key] or pages
        assert set(pages) - {""} <= set(known), key
