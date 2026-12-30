"""Tests for the catalogue manifests and their loader."""

import gzip

import pytest
import yaml

from space_map_data.constants.manifests import catalogues, check_observers
from space_map_data.constants.manifests.catalogues import (
    MANIFESTS_DIR,
    CdsFiles,
    RemoteFile,
    ZenodoFiles,
    check_makers,
    load_catalogues,
)
from space_map_data.download.common import PROVIDERS_CLASSES
from space_map_data.download.providers.dust.remote import DustMapDownloader
from space_map_data.download.providers.stars import (
    el_badry,
    msc,
    obrien_white_dwarfs,
    orb6,
    sbx,
    wds,
)

GROUPS = sorted(path.stem for path in MANIFESTS_DIR.glob("*.yaml"))
# The terms that providers keep in code, by provider.
CODE_HELD_TERMS = {
    **{
        cls.name: cls.terms
        for cls in PROVIDERS_CLASSES
        if issubclass(cls, DustMapDownloader)
    },
    "el-badry": el_badry.TERMS,
    "msc": msc.TERMS,
    "obrien-white-dwarfs": obrien_white_dwarfs.TERMS,
    "orb6": orb6.TERMS,
    "sbx": sbx.TERMS,
    "wds": wds.TERMS,
}

ENTRY = {
    "key": "a-catalogue",
    "title": "A catalogue",
    "reference": "Author 2024",
    "license": "CC BY 4.0",
    "terms_url": "https://example.test/terms",
    "distribution": "open",
    "urls": ["https://example.test/data/table.csv"],
}
# Makers outside every database right: open.
NO_LICENCE = ENTRY | {"license": "None stated.", "makers": ["United States", "Chile"]}


@pytest.fixture
def load(tmp_path, monkeypatch):
    """Load a manifest made of the given entries."""
    monkeypatch.setattr(catalogues, "MANIFESTS_DIR", tmp_path)

    def run(*entries: dict):
        (tmp_path / "test.yaml").write_text(yaml.safe_dump({"catalogues": entries}))
        return load_catalogues("test")

    return run


class TestManifests:
    """The manifests in the repository."""

    def test_one_manifest_for_each_object_class(self):
        assert GROUPS == [
            "black-holes",
            "galaxies",
            "galaxy-structure",
            "nebulae",
            "star-clusters",
            "stellar-models",
            "stellar-parameters",
            "stellar-remnants",
            "transients",
        ]

    @pytest.mark.parametrize("group", GROUPS)
    def test_every_entry_is_valid(self, group):
        assert load_catalogues(group)

    def test_no_key_is_used_by_two_manifests(self):
        keys = [c.key for group in GROUPS for c in load_catalogues(group)]
        assert len(keys) == len(set(keys))


class TestLoader:
    """What the loader reads from one entry."""

    def test_a_plain_url_keeps_its_file_name(self, load):
        (entry,) = load(ENTRY)
        assert entry.urls == (
            RemoteFile("https://example.test/data/table.csv", "table.csv"),
        )
        assert entry.refresh_days is None

    def test_a_url_mapping_can_name_and_post(self, load):
        url = {
            "url": "https://example.test/export",
            "name": "export.csv",
            "method": "POST",
            "data": {"all": "1"},
        }
        (entry,) = load(ENTRY | {"urls": [url]})
        assert entry.urls == (
            RemoteFile(
                "https://example.test/export", "export.csv", "POST", (("all", "1"),)
            ),
        )

    def test_a_url_mapping_can_flag_an_html_labelled_attachment(self, load):
        url = {"url": "https://example.test/get?id=1", "name": "a.fits"}
        (entry,) = load(ENTRY | {"urls": [url | {"attachment": True}]})
        assert entry.urls[0].attachment
        (entry,) = load(ENTRY | {"urls": [url]})
        assert not entry.urls[0].attachment

    def test_cds_and_zenodo_sources(self, load):
        source = {
            "urls": None,
            "cds": {"catalogue": "J/A+A/1/A1", "files": ["main.dat.gz"]},
            "zenodo": {"record": 42},
            "refresh_days": 30,
        }
        (entry,) = load(ENTRY | source)
        assert entry.cds == CdsFiles("J/A+A/1/A1", ("main.dat.gz",))
        assert entry.zenodo == ZenodoFiles(42)
        assert entry.refresh_days == 30

    def test_legacy_bricks_load_as_their_files(self, load):
        bricks = {"release": "dr11", "files": ["image-g", "maskbits"]}
        (entry,) = load(
            ENTRY | {"urls": None, "legacy_bricks": bricks | {"south": ["1890p260"]}}
        )
        south = "https://portal.nersc.gov/cfs/cosmo/data/legacysurvey/dr11/south"
        assert entry.urls == (
            RemoteFile(
                f"{south}/coadd/189/1890p260/legacysurvey-1890p260-image-g.fits.fz",
                "189/legacysurvey-1890p260-image-g.fits.fz",
            ),
            RemoteFile(
                f"{south}/coadd/189/1890p260/legacysurvey-1890p260-maskbits.fits.fz",
                "189/legacysurvey-1890p260-maskbits.fits.fz",
            ),
            RemoteFile(
                f"{south}/tractor/189/tractor-1890p260.fits",
                "189/tractor-1890p260.fits",
            ),
        )

    def test_a_brick_list_file_adds_its_bricks(self, load, tmp_path):
        with gzip.open(tmp_path / "bricks.txt.gz", "wt") as f:
            f.write("north 2019p475\nsouth 0001m010\n")
        bricks = {"release": "dr11", "files": ["image-g"], "list": "bricks.txt.gz"}
        (entry,) = load(
            ENTRY | {"urls": None, "legacy_bricks": bricks | {"south": ["1890p260"]}}
        )
        assert [f.name for f in entry.urls[::2]] == [
            "000/legacysurvey-0001m010-image-g.fits.fz",
            "189/legacysurvey-1890p260-image-g.fits.fz",
            "201/legacysurvey-2019p475-image-g.fits.fz",
        ]
        assert "/north/coadd/201/" in entry.urls[4].url

    def test_a_brick_of_both_regions_is_refused(self, load, tmp_path):
        with gzip.open(tmp_path / "bricks.txt.gz", "wt") as f:
            f.write("north 1890p260\n")
        bricks = {"release": "dr11", "files": ["image-g"], "list": "bricks.txt.gz"}
        with pytest.raises(ValueError, match="named in north and south"):
            load(
                ENTRY
                | {"urls": None, "legacy_bricks": bricks | {"south": ["1890p260"]}}
            )

    def test_sdss_frames_load_as_their_files(self, load):
        run = {"run": 3366, "camcols": [1, 2], "fields": [51, 52]}
        frames = {"release": "dr17", "rerun": 301, "bands": ["g", "r"], "runs": [run]}
        (entry,) = load(ENTRY | {"urls": None, "sdss_frames": frames})
        assert len(entry.urls) == 8
        assert entry.urls[1] == RemoteFile(
            "https://data.sdss.org/sas/dr17/eboss/photoObj/frames/301/3366/1/"
            "frame-r-003366-1-0051.fits.bz2",
            "3366/1/frame-r-003366-1-0051.fits.bz2",
        )
        assert entry.urls[-1].name == "3366/2/frame-r-003366-2-0052.fits.bz2"

    @pytest.mark.parametrize(
        "change,message",
        [
            ({"key": "Not A Slug"}, "lower-case slug"),
            (
                {"legacy_bricks": {"release": "dr11", "files": [], "east": []}},
                "`legacy_bricks` fields",
            ),
            (
                {"legacy_bricks": {"files": ["image-g"], "north": ["2019p475"]}},
                "`legacy_bricks.release` is missing",
            ),
            (
                {"legacy_bricks": {"release": "dr11", "files": ["image-g"]}},
                "`legacy_bricks` names no bricks",
            ),
            (
                {"sdss_frames": {"release": "dr17", "rerun": 301, "bands": ["g"]}},
                "`sdss_frames.runs` is missing",
            ),
            (
                {
                    "sdss_frames": {
                        "release": "dr17",
                        "rerun": 301,
                        "bands": ["g"],
                        "runs": [{"run": 1, "fields": [1, 2]}],
                    }
                },
                "an SDSS run needs",
            ),
            (
                {
                    "sdss_frames": {
                        "release": "dr17",
                        "rerun": 301,
                        "bands": ["g"],
                        "runs": [{"run": 1, "camcols": [1], "fields": [2, 1]}],
                    }
                },
                "has fields 2 to 1",
            ),
            (
                {
                    "sdss_frames": {
                        "release": "dr17",
                        "rerun": 301,
                        "bands": ["g"],
                        "runs": [{"run": 1, "camcols": [1], "fields": [51]}],
                    }
                },
                "run 1 needs `fields` as",
            ),
            (
                {
                    "sdss_frames": {
                        "release": "dr17",
                        "rerun": 301,
                        "bands": ["g", "V"],
                        "runs": [{"run": 1, "camcols": [1], "fields": [1, 2]}],
                    }
                },
                "SDSS has no bands",
            ),
            (
                {
                    "sdss_frames": {
                        "release": "dr17",
                        "rerun": 301,
                        "bands": ["g"],
                        "runs": [],
                        "band": "g",
                    }
                },
                "unknown `sdss_frames` fields",
            ),
            ({"license": ""}, "`license` is missing"),
            ({"terms_url": None}, "`terms_url` is missing"),
            ({"distribution": "free"}, "unknown distribution"),
            ({"urls": []}, "no `cds`, `zenodo` or `urls`"),
            ({"refresh_day": 7}, "unknown fields"),
            ({"refresh_days": "30"}, "whole number of days"),
            ({"distribution_reason": ""}, "`distribution_reason` must be text"),
            ({"urls": [{"url": "https://example.test/a", "nmae": "a"}]}, "URL fields"),
            (
                {"urls": [{"url": "https://example.test/a", "attachment": "yes"}]},
                "true or false",
            ),
            ({"urls": ["https://a.test/t.csv", "https://b.test/t.csv"]}, "repeated"),
            ({"urls": ["https://example.test/ReadMe"]}, "writes"),
            ({"makers": "Chile"}, "list of countries"),
            ({"makers": ["Germny"]}, "unknown countries"),
            (NO_LICENCE | {"makers": []}, "names `makers`"),
            (NO_LICENCE | {"distribution": "undecided"}, "not `undecided`"),
            (NO_LICENCE | {"distribution": "non-commercial"}, "give `open`"),
            (NO_LICENCE | {"makers": ["Chile", "Spain"]}, "give `non-commercial`"),
        ],
    )
    def test_a_bad_entry_is_refused(self, load, change, message):
        with pytest.raises(ValueError, match=message):
            load(ENTRY | change)

    @pytest.mark.parametrize(
        "change",
        [
            {},
            {"makers": ["Spain"], "distribution": "non-commercial"},
            {"makers": ["Spain"], "distribution": "site-only"},
            {"makers": ["Spain"], "distribution_reason": "The right ran out."},
        ],
    )
    def test_the_makers_set_the_tier_of_a_source_with_no_licence(self, load, change):
        (entry,) = load(NO_LICENCE | change)
        assert entry.makers == tuple((NO_LICENCE | change)["makers"])

    def test_a_repeated_key_is_refused(self, load):
        with pytest.raises(ValueError, match="repeated keys"):
            load(ENTRY, ENTRY)


class TestCodeHeldTerms:
    """The terms that providers keep in code follow the makers rule."""

    @pytest.mark.parametrize("name", sorted(CODE_HELD_TERMS))
    def test_the_makers_give_the_tier(self, name):
        check_makers(CODE_HELD_TERMS[name], name)

    def test_a_licence_of_none_states_none(self):
        with pytest.raises(ValueError, match="names `makers`"):
            check_makers({"license": None, "distribution": "open"}, "a map")


class TestObservers:
    """An observer names one craft or one constellation."""

    def test_craft_and_constellation(self):
        entry = {
            "observers": [
                {"id": "probe-1", "instrument": "MSI", "role": "partial"},
                {"group": "const-goes"},
            ]
        }
        craft, constellation = check_observers(entry, "x")
        assert (craft.id, craft.instrument, craft.partial) == ("probe-1", "MSI", True)
        assert (constellation.group, constellation.partial) == ("const-goes", False)

    @pytest.mark.parametrize(
        "item",
        [{}, {"id": "a", "group": "b"}, {"id": "a", "role": "primary"}, {"name": "a"}],
    )
    def test_refused(self, item):
        with pytest.raises(ValueError):
            check_observers({"observers": [item]}, "x")


class TestPageUrl:
    """The page that a credit links."""

    def test_the_terms_page_by_default(self, load):
        (entry,) = load(ENTRY)
        assert entry.page_url == ENTRY["terms_url"]

    def test_the_page_of_a_cds_catalogue(self, load):
        entry = {k: v for k, v in ENTRY.items() if k != "urls"}
        cds = {"catalogue": "J/A+A/1/A1", "files": ["main.dat"]}
        (catalogue,) = load(entry | {"cds": cds})
        assert catalogue.page_url.endswith("/viz-bin/cat/J/A+A/1/A1")

    def test_its_own(self, load):
        page = "https://example.test/page"
        (entry,) = load(ENTRY | {"page_url": page})
        assert entry.page_url == page
