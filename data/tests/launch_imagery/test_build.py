from dataclasses import asdict, dataclass, replace
from types import SimpleNamespace
from typing import ClassVar

import pytest

from space_map_data.ingest.providers.textures.tiles import signature_version
from space_map_data.launch_imagery import build, sources
from space_map_data.launch_imagery.build import SiteBuilder
from space_map_data.launch_imagery.sites import ImagerySite, _naip
from space_map_data.launch_imagery.structures import files
from space_map_data.launch_imagery.structures.config import CAPE_CANAVERAL

SITES = [ImagerySite(slug, slug, ()) for slug in ("bad", "new", "same", "absent")]


@dataclass
class _Sources:
    complete: bool


class _Builder:
    version = "v2"

    def __init__(self, site: ImagerySite, _served: object) -> None:
        self.site = site
        self.sources = _Sources(site.slug != "absent")
        self.out = build.BUILD_DIR / site.slug / self.version

    def build(self, _workers: int) -> None:
        if self.site.slug == "bad":
            raise ValueError
        self.out.mkdir(parents=True)


@pytest.fixture
def served(tmp_path, monkeypatch):
    class Served:
        descriptor = tmp_path / "metadata.json"
        installed: ClassVar[list[str]] = []
        kept: ClassVar[list[str]] = []

        def sites(self) -> list[ImagerySite]:
            return SITES

        def keep(self, sites) -> None:
            self.kept.extend(site.slug for site in sites)

        def version(self, site: ImagerySite) -> str:
            return "v2" if site.slug == "same" else "v1"

        def install(self, _built, site: ImagerySite) -> None:
            self.installed.append(site.slug)

    monkeypatch.setattr(build, "BUILD_DIR", tmp_path / "builds")
    monkeypatch.setattr(build, "KEPT_DIR", tmp_path / "kept")
    monkeypatch.setattr(build, "SiteBuilder", _Builder)
    monkeypatch.setattr(build, "Served", Served)
    return Served


def _builder(site: ImagerySite, heights: int = 1) -> SiteBuilder:
    served = SimpleNamespace(
        info={"version": "v1"}, heights=SimpleNamespace(signature=[heights])
    )
    # The builder reads no more of a Served.
    return SiteBuilder(site, served)  # ty: ignore[invalid-argument-type]


class TestVersion:
    def test_a_site_without_structures_signs_nothing_of_them(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
        site = ImagerySite("cape", "Cape", ((-80.6, 28.6),))
        # A key more, even an empty one, builds all sites anew.
        signature = {
            "recipe": build._RECIPE,
            "pyramid": "v1",
            "site": {
                "slug": "cape",
                "name": "Cape",
                "places": ((-80.6, 28.6),),
                "photo": None,
            },
            "files": [],
        }
        assert _builder(site).version == signature_version(signature)

    def test_what_only_some_sites_have_is_signed_only_there(self):
        plain = replace(CAPE_CANAVERAL, heights=())
        said = asdict(plain, dict_factory=build._said)
        assert "rebuilt" not in said and "heights" not in said
        assert asdict(CAPE_CANAVERAL, dict_factory=build._said)["heights"]
        for flight in CAPE_CANAVERAL.flights:
            assert "leans" not in asdict(flight, dict_factory=build._said)
        other = replace(CAPE_CANAVERAL, rebuilt=True)
        assert asdict(other, dict_factory=build._said)["rebuilt"]

    def test_structures_are_made_again_on_other_heights(self, tmp_path, monkeypatch):
        heights = tmp_path / "heights.tif"
        monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
        monkeypatch.setattr(files, "HEIGHTS", heights)
        photo = _naip(2025, 16, 0.3, ("Q2",))
        place = (-80.6, 28.6)
        site = ImagerySite("cape", "Cape", (place,), photo, CAPE_CANAVERAL)
        versions = {_builder(site).version}
        for text in ("a", "a longer one"):
            heights.write_text(text)
            versions.add(_builder(site).version)
        assert len(versions) == 3

    def test_a_ground_of_lidar_is_made_again_on_a_new_pyramid(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)
        place = (-80.6, 28.6)
        for lidar in ("cloud", None):
            structures = replace(CAPE_CANAVERAL, lidar=lidar)
            photo = _naip(2025, 16, 0.3, ("Q2",))
            site = ImagerySite("cape", "Cape", (place,), photo, structures)
            first, second = (_builder(site, at).version for at in (1, 2))
            assert (first != second) == bool(lidar)


class TestRefresh:
    def test_a_site_that_fails_does_not_stop_the_others(self, served):
        served.descriptor.touch()
        build.refresh()
        assert served.installed == ["new"]
        assert served.kept == [site.slug for site in SITES]

    def test_keeps_only_the_tiles_of_sites_with_a_photo(self, served, monkeypatch):
        served.descriptor.touch()
        pictured = ImagerySite("pictured", "", (), _naip(2025, 14, 1.2, ("Q2",)))
        monkeypatch.setattr(served, "sites", lambda _: [*SITES, pictured])
        for slug in ("pictured", "same", "gone"):
            (build.KEPT_DIR / slug / "block").mkdir(parents=True)
        (build.KEPT_DIR / ".directory").touch()
        build.refresh()
        assert {path.name for path in build.KEPT_DIR.iterdir()} == {
            "pictured",
            ".directory",
        }

    @pytest.mark.parametrize(
        ("host", "installed"), [("absent", []), ("new", ["hosted"])]
    )
    def test_a_hosted_site_waits_for_its_host(
        self, served, monkeypatch, host, installed
    ):
        served.descriptor.touch()
        hosted = ImagerySite("hosted", "", (), host=host)
        monkeypatch.setattr(served, "sites", lambda _: [*SITES, hosted])
        shown = served.version
        monkeypatch.setattr(
            served,
            "version",
            lambda self, site: None if site.slug == "absent" else shown(self, site),
        )
        build.refresh()
        assert served.installed[1:] == installed

    def test_does_nothing_without_a_map_of_earth(self, served):
        build.refresh()
        assert served.installed == []
