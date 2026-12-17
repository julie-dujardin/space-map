"""The citations of the orbits and held stars that the System tiles serve."""

from itertools import combinations

import pytest

from space_map_data.constants.stars import (
    binaries,
    compact_masses,
    disk_axes,
    literature,
    nicer,
    xray_ephemerides,
)
from space_map_data.export.extrasolar import citations
from space_map_data.export.extrasolar.citations import cite
from space_map_data.extrasolar.sources import distances

ADS = citations.ADS_URL
GAIA_DR4 = citations.GAIA_DR4_PAPER
GAIA_DR3_ORBITS = citations.GAIA_DR3_ORBITS_PAPER


class TestPapers:
    def test_every_binary_cites_a_known_paper(self):
        for binary in binaries.BINARIES.values():
            assert binary.reference in citations.PAPERS

    def test_every_literature_value_cites_a_known_paper(self):
        tables = (
            literature.DISTANCES,
            literature.RADII,
            literature.TEFFS,
            literature.LOGGS,
            literature.MASSES,
        )
        for value in (value for table in tables for value in table.values()):
            assert value.reference in citations.PAPERS

    def test_every_inclination_cites_a_paper_of_its_table(self):
        for inclination in compact_masses.INCLINATIONS.values():
            assert inclination.reference in compact_masses.REFERENCES

    def test_every_x_ray_distance_cites_a_known_paper(self):
        found = [d.reference for d in compact_masses.DISTANCES.values()]
        others = [*compact_masses.OTHER_STARS.values()]
        others += compact_masses.OTHER_COUNTERPARTS.values()
        for reference in [*found, *others]:
            assert reference in citations.PAPERS

    def test_every_disk_axis_cites_papers_of_its_table(self):
        for axis in disk_axes.AXES.values():
            assert axis.references
            assert set(axis.references) <= set(disk_axes.REFERENCES)

    def test_the_paper_tables_share_no_key(self):
        tables = (
            literature,
            binaries,
            compact_masses,
            disk_axes,
            xray_ephemerides,
            distances,
            nicer,
        )
        for one, other in combinations(tables, 2):
            assert not set(one.REFERENCES) & set(other.REFERENCES)
        assert len(citations.PAPERS) == sum(len(t.REFERENCES) for t in tables)

    def test_a_clouds_distance_cites_its_paper(self):
        for cloud in distances.CLOUDS:
            found = cite({"source": "magellanic-clouds", "reference": cloud.reference})
            assert found["url"] == distances.REFERENCES[cloud.reference].url

    def test_an_x_ray_binary_orbit_cites_its_ephemeris(self):
        found = cite({"source": "fortin-lmxb", "reference": "torres_2019"})
        assert found["short"] == "Torres et al. 2019"

    def test_a_paper_key(self):
        assert cite({"source": "literature", "reference": "doyle_2011"}) == {
            "source": "literature",
            "reference": "doyle_2011",
            "short": "Doyle et al. 2011",
            "title": "Kepler-16: A Transiting Circumbinary Planet (Science 333, 1602)",
            "url": "https://doi.org/10.1126/science.1210923",
        }

    def test_an_unknown_key_has_no_work(self):
        found = cite({"source": "literature", "reference": "nobody_1900"})
        assert found["reference"] == "nobody_1900"
        assert (found["short"], found["title"], found["url"]) == (None, None, None)


class TestCatalogues:
    @pytest.mark.parametrize(
        ("source", "reference", "url"),
        [
            ("sbx", "2002AJ....124.1144L", ADS + "2002AJ....124.1144L"),
            ("sbx", "2021A&A...653A..49B", ADS + "2021A%26A...653A..49B"),
            ("msc", "SB9_2192 2002AJ....124.1144L", ADS + "2002AJ....124.1144L"),
            ("msc", "2021A&A...653A..49B 12.68y", ADS + "2021A%26A...653A..49B"),
            ("msc", "2026arXiv260329274K", ADS + "2026arXiv260329274K"),
            ("fortin-hmxb", "2020ATel13452....1K", ADS + "2020ATel13452....1K"),
            # Cut short in the MSC: no bibcode.
            ("msc", "2018A&A...619..32B = Del1999", None),
            ("msc", "VB6_Msn2023  I_1477 Gr.2", None),
            ("msc", "Tok 2025, prelim.", None),
            ("orb6", "Msn2023", None),
            ("sbx", None, None),
        ],
    )
    def test_a_bibcode_links_to_ads(self, source, reference, url):
        found = cite({"source": source, "reference": reference})
        assert found["url"] == url
        assert found["short"] is None and found["title"] is None

    @pytest.mark.parametrize(
        ("source", "reference", "work"),
        [
            ("gaia-dr4-orbits", "4338096422163308546", GAIA_DR4),
            # The MSC took these orbits from Gaia DR3.
            ("msc", "NSS SB1", GAIA_DR3_ORBITS),
            ("msc", "DR3 AORB syspect", GAIA_DR3_ORBITS),
        ],
    )
    def test_the_gaia_orbits(self, source, reference, work):
        found = cite({"source": source, "reference": reference})
        assert (found["short"], found["title"], found["url"]) == tuple(work)
        assert found["reference"] == reference
