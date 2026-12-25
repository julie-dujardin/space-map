from dataclasses import dataclass
from typing import ClassVar

import pytest

from space_map_data.ingest.providers.textures.tiles import signature_version
from space_map_data.launch_imagery import build, sources
from space_map_data.launch_imagery.build import SiteBuilder
from space_map_data.launch_imagery.sites import ImagerySite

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
    monkeypatch.setattr(build, "SiteBuilder", _Builder)
    monkeypatch.setattr(build, "Served", Served)
    return Served


class TestVersion:
    def test_a_site_without_structures_signs_nothing_of_them(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(sources, "SOURCES_TEXTURES_DIR", tmp_path)

        class Served:
            info: ClassVar[dict] = {"version": "v1"}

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
        # The builder reads only the info of a Served.
        builder = SiteBuilder(site, Served())  # ty: ignore[invalid-argument-type]
        assert builder.version == signature_version(signature)


class TestRefresh:
    def test_a_site_that_fails_does_not_stop_the_others(self, served):
        served.descriptor.touch()
        build.refresh()
        assert served.installed == ["new"]
        assert served.kept == [site.slug for site in SITES]

    def test_does_nothing_without_a_map_of_earth(self, served):
        build.refresh()
        assert served.installed == []
