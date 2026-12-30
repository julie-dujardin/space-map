"""Tests for space_map_data.export.systems."""

import gzip
import json
from typing import Any, ClassVar

import orjson
import pytest
from sqlalchemy.orm import Session

from space_map_data.constants.manifests import joined_credit
from space_map_data.export.objects.body_radius import BodyRadii, literature_shapes
from space_map_data.export.systems import (
    TextureLayers,
    _tiers_from_meta,
    clouds_block,
    displacement_block,
    load_orientation,
    load_skybox_metadata,
    load_texture_metadata,
    night_block,
    patch_object_bundles,
    skybox_block,
    specular_block,
    texture_attribution,
    tiles_block,
    write_system_metadata,
)
from space_map_data.models.object import Object, ObjectType
from tests.export.conftest import layers_of


class TestTextureAttribution:
    """texture_attribution extracts the user-facing subset of texture metadata."""

    def test_carries_required_fields(self):
        meta = {
            "source": "https://example.com",
            "organisation": "NASA",
            "type": "cylindrical",
        }
        assert texture_attribution(meta) == meta

    def test_omits_missing_optional_fields(self):
        result = texture_attribution(
            {
                "source": "https://example.com",
                "organisation": "NASA",
                "type": "cylindrical",
                "attribution": None,
                "description": None,
                "frames": None,
            }
        )
        assert "attribution" not in result
        assert "description" not in result
        assert "frames" not in result

    def test_passes_frames_through_for_monthly(self):
        """Renderers need `frames` to format the per-month tier URL."""
        result = texture_attribution(
            {
                "source": "https://example.com",
                "organisation": "NASA",
                "type": "cylindrical_monthly",
                "frames": 12,
            }
        )
        assert result["frames"] == 12
        assert result["type"] == "cylindrical_monthly"


class TestTiersFromMeta:
    """_tiers_from_meta normalises the two on-disk export shapes."""

    def test_flat_exports_return_tier_keys(self):
        meta = {
            "type": "cylindrical",
            "exports": {
                "low": {"size_bytes": 1},
                "medium": {"size_bytes": 1},
                "high": {"size_bytes": 1},
            },
        }
        assert _tiers_from_meta(meta) == ["high", "low", "medium"]

    def test_monthly_exports_return_tier_keys_from_first_frame(self):
        meta = {
            "type": "cylindrical_monthly",
            "exports": {
                "01": {"low": {"size_bytes": 1}, "medium": {"size_bytes": 1}},
                "02": {"low": {"size_bytes": 1}, "medium": {"size_bytes": 1}},
            },
        }
        assert _tiers_from_meta(meta) == ["low", "medium"]

    def test_empty_exports_returns_empty(self):
        assert _tiers_from_meta({"type": "cylindrical", "exports": {}}) == []


class TestCloudsBlock:
    """clouds_block carries the export id, tiers, coverage runs, and
    attribution fields."""

    def test_carries_export_id_tiers_frames_and_required_fields(self):
        meta = {
            "id": "naif-399_clouds",
            "source": "https://example.com/clouds.png",
            "organisation": "EUMETSAT",
            "type": "clouds_overlay",
            "tiers": ["low", "medium"],
            "frames": ["2026050100", "2026050103"],
        }
        block = clouds_block(meta)
        assert block["id"] == "naif-399_clouds"
        assert block["tiers"] == ["low", "medium"]
        assert block["frames"] == ["2026050100", "2026050103"]
        assert block["source"] == "https://example.com/clouds.png"
        assert block["organisation"] == "EUMETSAT"
        assert block["type"] == "clouds_overlay"
        assert "attribution" not in block
        assert "description" not in block

    STACK: ClassVar[dict[str, Any]] = {
        "id": "naif-399_cloudstack",
        "tiers": ["medium", "low"],
        "frames": ["2026050100"],
        "height_km": 20.0,
        "digests": {"2026050100": {"sha256": "x"}},
        "model_digests": {},
    }

    def _meta(self, **extra) -> dict:
        return {
            "id": "naif-399_clouds",
            "source": "https://example.com",
            "organisation": "EUMETSAT",
            "type": "clouds_overlay",
            "tiers": ["low"],
            "frames": ["2026050100"],
            **extra,
        }

    def test_the_stacked_set_is_its_own_block(self):
        tiles = {
            "id": "naif-399_cloudstack",
            "tile_size": 1024,
            "max_level": 3,
            "version": "abc",
            "source": "https://example.com",
            "organisation": "EUMETSAT",
            "since": "2026050100",
        }
        older = clouds_block(self._meta())
        block = clouds_block(self._meta(stack={**self.STACK, "tiles": tiles}))

        # The keys of deployed readers stay as they were.
        assert {k: v for k, v in block.items() if k != "stack"} == older
        assert block["stack"] == {
            "id": "naif-399_cloudstack",
            "tiers": ["low", "medium"],
            "frames": ["2026050100"],
            "height_km": 20.0,
            "tiles": tiles_block(tiles),
        }

    def test_carries_the_model_block_only_where_set(self):
        assert "model" not in clouds_block(self._meta(stack=self.STACK))["stack"]
        model = {"coverage": [["2026050100", "2026050100"]], "fields": ["base"]}
        block = clouds_block(self._meta(stack={**self.STACK, "model": model}))
        assert block["stack"]["model"] == model
        assert "model" not in block

    def test_carries_optional_attribution_and_description(self):
        block = clouds_block(
            {
                "id": "naif-399_clouds",
                "source": "https://example.com",
                "organisation": "EUMETSAT",
                "type": "clouds_overlay",
                "attribution": "Contains modified EUMETSAT data",
                "description": "3-hour cadence overlay.",
                "tiers": ["low"],
                "frames": ["2026050100"],
            }
        )
        assert block["attribution"] == "Contains modified EUMETSAT data"
        assert block["description"] == "3-hour cadence overlay."

    def test_carries_the_tiles_and_their_first_snapshot(self):
        credit = {"source": "https://example.com", "organisation": "EUMETSAT"}
        block = clouds_block(
            {
                "id": "naif-399_clouds",
                **credit,
                "type": "clouds_overlay",
                "tiers": ["low"],
                "frames": ["2026050100"],
                "tiles": {
                    "id": "naif-399_clouds",
                    **credit,
                    "tile_size": 1024,
                    "max_level": 3,
                    "version": "v",
                    "since": "2026050100",
                    "digests": {},
                },
            }
        )
        assert block["tiles"]["since"] == "2026050100"
        assert "digests" not in block["tiles"]

    def test_carries_coverage_runs_when_present(self):
        block = clouds_block(
            {
                "id": "naif-399_clouds",
                "source": "https://example.com",
                "organisation": "EUMETSAT",
                "type": "clouds_overlay",
                "tiers": ["low"],
                "frames": ["2026050100", "2026050512"],
                "coverage": [
                    ["2026050100", "2026050121"],
                    ["2026050512", "2026050512"],
                ],
            }
        )
        assert block["coverage"] == [
            ["2026050100", "2026050121"],
            ["2026050512", "2026050512"],
        ]

    def test_omits_coverage_for_a_static_bundle(self):
        # Venus has one frame and no runs, so the key would carry an empty list.
        block = clouds_block(
            {
                "id": "naif-299_clouds",
                "source": "https://example.com",
                "organisation": "Björn Jónsson",
                "type": "clouds_overlay",
                "tiers": ["low"],
                "frames": ["static"],
            }
        )
        assert "coverage" not in block


class TestLoadCloudsMetadata:
    """The clouds layer strips the `_clouds` suffix and isolates the bundle."""

    def _seed(self, out_dir, body_dir_name: str, meta: dict) -> None:
        body = out_dir / "textures" / body_dir_name
        body.mkdir(parents=True)
        (body / "metadata.json").write_text(json.dumps(meta))

    def test_keys_by_host_body_id(self, tmp_path):
        self._seed(
            tmp_path,
            "naif-399_clouds",
            {"id": "naif-399_clouds", "type": "clouds_overlay"},
        )
        result = TextureLayers.load(tmp_path).clouds
        assert set(result.keys()) == {"naif-399"}
        assert result["naif-399"]["id"] == "naif-399_clouds"

    def test_ignores_regular_texture_directories(self, tmp_path):
        self._seed(tmp_path, "naif-499", {"id": "naif-499", "type": "cylindrical"})
        assert TextureLayers.load(tmp_path).clouds == {}

    def test_missing_textures_dir_returns_empty(self, tmp_path):
        assert TextureLayers.load(tmp_path).clouds == {}

    def test_the_stacked_set_brings_its_own_pyramid(self, tmp_path):
        stack = {"id": "naif-399_cloudstack", "frames": []}
        self._seed(
            tmp_path,
            "naif-399_clouds",
            {"id": "naif-399_clouds", "type": "clouds_overlay", "stack": stack},
        )
        # The stacked set's folder holds pictures only.
        (tmp_path / "textures" / "naif-399_cloudstack").mkdir()
        for bundle in ("naif-399_clouds", "naif-399_cloudstack"):
            (tmp_path / "tiles" / bundle).mkdir(parents=True)
            (tmp_path / "tiles" / bundle / "metadata.json").write_text(
                json.dumps({"id": bundle})
            )

        layers = TextureLayers.load(tmp_path)

        meta = layers.clouds["naif-399"]
        assert meta["tiles"]["id"] == "naif-399_clouds"
        assert meta["stack"]["tiles"]["id"] == "naif-399_cloudstack"
        assert layers.textures == {}

    SATELLITE = "Contains modified EUMETSAT data"
    CREDITS = (
        {
            "organisation": "EUMETSAT",
            "source": "https://example.com",
            "attribution": SATELLITE,
        },
        {"organisation": "NOAA", "source": "https://example.com/polar"},
    )

    def _credited(self, tmp_path, models: dict[str, list[str]], **extra) -> dict:
        """The loaded metadata of a bundle whose model pictures of ``frame``
        are of ``models``, by frame, as the ingest records them."""
        stack = {
            "id": "naif-399_cloudstack",
            "tiers": [],
            "frames": [],
            "height_km": 20.0,
            "model_digests": {
                frame: {"sha256": frame, "models": names}
                for frame, names in models.items()
            },
            **extra,
        }
        self._seed(
            tmp_path,
            "naif-399_clouds",
            {
                "id": "naif-399_clouds",
                "type": "clouds_overlay",
                **joined_credit(list(self.CREDITS)),
                "credits": list(self.CREDITS),
                "tiers": [],
                "frames": [],
                "stack": stack,
            },
        )
        return TextureLayers.load(tmp_path).clouds["naif-399"]

    def test_credits_the_models_of_the_exported_pictures(self, tmp_path):
        meta = self._credited(
            tmp_path,
            {"2026050100": ["gfs"], "2026050103": ["icon"], "2026050106": ["icon"]},
            model={"frames": ["2026050100", "2026050103"]},
        )
        assert meta["attribution"] == (
            f"{self.SATELLITE}. Cloud layers: modified from Deutscher Wetterdienst "
            "ICON, CC BY 4.0. Cloud layers: modified from NOAA GFS"
        )
        assert meta["organisation"] == "EUMETSAT, NOAA, DWD"
        block = clouds_block(meta)
        assert block["attribution"] == meta["attribution"]
        assert [work["organisation"] for work in block["credits"]] == [
            "EUMETSAT",
            "NOAA",
            "DWD",
            "NOAA",
        ]

    def test_credits_the_model_of_the_winds(self, tmp_path):
        meta = self._credited(
            tmp_path,
            {"2026050100": ["icon", "gfs"]},
            model={"frames": ["2026050100"]},
        )
        assert meta["attribution"].endswith(
            "ICON, CC BY 4.0. Cloud layers: modified from NOAA GFS"
        )

    def test_a_model_not_exported_is_not_credited(self, tmp_path):
        meta = self._credited(
            tmp_path,
            {"2026050100": ["gfs"], "2026050103": ["icon"]},
            model={"frames": ["2026050100"]},
        )
        assert meta["attribution"] == (
            f"{self.SATELLITE}. Cloud layers: modified from NOAA GFS"
        )
        assert meta["organisation"] == "EUMETSAT, NOAA"

    def test_no_model_pictures_keeps_the_stored_credit(self, tmp_path):
        meta = self._credited(tmp_path, {"2026050100": ["icon"]})
        assert meta["attribution"] == self.SATELLITE
        assert meta["organisation"] == "EUMETSAT, NOAA"


class TestLoadTextureMetadataFiltersClouds:
    """Surface-texture loader must skip `_clouds` bundles so they're not double-credited."""

    def test_skips_clouds_directory(self, tmp_path):
        (tmp_path / "textures" / "naif-399").mkdir(parents=True)
        (tmp_path / "textures" / "naif-399" / "metadata.json").write_text(
            json.dumps({"id": "naif-399", "type": "cylindrical_monthly"})
        )
        (tmp_path / "textures" / "naif-399_clouds").mkdir(parents=True)
        (tmp_path / "textures" / "naif-399_clouds" / "metadata.json").write_text(
            json.dumps({"id": "naif-399_clouds", "type": "clouds_overlay"})
        )
        result = load_texture_metadata(tmp_path)
        assert set(result.keys()) == {"naif-399"}

    def test_skips_night_directory(self, tmp_path):
        (tmp_path / "textures" / "naif-399").mkdir(parents=True)
        (tmp_path / "textures" / "naif-399" / "metadata.json").write_text(
            json.dumps({"id": "naif-399", "type": "cylindrical"})
        )
        (tmp_path / "textures" / "naif-399_night").mkdir(parents=True)
        (tmp_path / "textures" / "naif-399_night" / "metadata.json").write_text(
            json.dumps({"id": "naif-399_night", "type": "cylindrical_night_lights"})
        )
        result = load_texture_metadata(tmp_path)
        assert set(result.keys()) == {"naif-399"}


class TestTilesBlock:
    """A bundle's tile pyramid rides inside its texture or displacement block."""

    DESCRIPTOR: ClassVar[dict[str, Any]] = {
        "id": "naif-499",
        "type": "cylindrical",
        "source": "https://example.com/232m",
        "organisation": "USGS",
        "license": "Public domain",
        "distribution": None,
        "attribution": "Viking MDIM 2.1",
        "version": "0123456789",
        "tile_size": 1024,
        "max_level": 6,
        "levels": [],
    }

    @staticmethod
    def _write(root, kind: str, bundle_id: str, meta: dict) -> None:
        (root / kind / bundle_id).mkdir(parents=True)
        (root / kind / bundle_id / "metadata.json").write_text(json.dumps(meta))

    def test_texture_block_carries_the_pyramid_and_its_own_credit(self, tmp_path):
        self._write(
            tmp_path,
            "textures",
            "naif-499",
            {
                "id": "naif-499",
                "source": "https://example.com/925m",
                "organisation": "USGS",
                "type": "cylindrical",
            },
        )
        self._write(tmp_path, "tiles", "naif-499", self.DESCRIPTOR)

        block = texture_attribution(load_texture_metadata(tmp_path)["naif-499"])
        assert block["source"] == "https://example.com/925m"
        assert block["tiles"] == {
            "id": "naif-499",
            "tile_size": 1024,
            "max_level": 6,
            "version": "0123456789",
            "source": "https://example.com/232m",
            "organisation": "USGS",
            "license": "Public domain",
            "attribution": "Viking MDIM 2.1",
        }

    def test_bundle_without_a_pyramid_has_no_tiles_key(self, tmp_path):
        self._write(
            tmp_path,
            "textures",
            "naif-499",
            {
                "id": "naif-499",
                "source": "https://example.com",
                "organisation": "USGS",
                "type": "cylindrical",
            },
        )
        block = texture_attribution(load_texture_metadata(tmp_path)["naif-499"])
        assert "tiles" not in block

    def test_patch_states_its_tiles_and_its_cap(self):
        patch = {
            "id": "phoenix",
            "name": "Phoenix",
            "cap": "north",
            "max_level": 16,
            "map_levels": 4,
            "x": [1, 2],
            "y": [3, 4],
            "version": "abcdef0123",
            "source": "https://example.com/phoenix",
            "organisation": "USGS",
            "license": "CC0 1.0",
            "files": ["site.tif"],
            "bounds": {"west": 0.0, "east": 1.0, "south": 0.0, "north": 1.0},
        }
        (block,) = tiles_block({**self.DESCRIPTOR, "patches": [patch]})["patches"]
        assert block["cap"] == "north"
        assert "files" not in block and "bounds" not in block and "name" not in block

    def test_patch_states_its_structures(self):
        work = {
            "organisation": "USGS",
            "source": "https://example.com/lidar",
            "license": "Public domain",
            "attribution": "USGS",
        }
        standing = {"version": "abcdef0123", "credits": [work]}
        patch = {
            "id": "cape",
            "structures": {**standing, "tiles": 486, "size_bytes": 9_000_000},
        }
        (block,) = tiles_block({**self.DESCRIPTOR, "patches": [patch]})["patches"]
        assert block["structures"] == standing

    def test_patch_on_a_wider_one_states_its_rows(self):
        patch = {
            "id": "pad",
            "min_level": 12,
            "max_level": 16,
            "x": [0, 31],
            "y": [0, 15],
            "rows": {"level": 14, "x": [[0, 3], [2, 7], [2, 7], [4, 7]]},
        }
        (block,) = tiles_block({**self.DESCRIPTOR, "patches": [patch]})["patches"]
        assert block == patch

    def test_monthly_pyramid_states_its_frames(self):
        block = tiles_block({**self.DESCRIPTOR, "frames": 12})
        assert block["frames"] == 12

    @pytest.mark.parametrize(
        ("layer", "build"),
        [("night", night_block), ("glow", night_block), ("specular", specular_block)],
    )
    def test_sibling_layers_carry_their_pyramid(self, tmp_path, layer, build):
        bundle = f"naif-399_{layer}"
        self._write(
            tmp_path,
            "textures",
            bundle,
            {
                "id": bundle,
                "source": "https://example.com",
                "organisation": "NASA",
                "type": "cylindrical",
                "exports": {"low": {}},
            },
        )
        self._write(tmp_path, "tiles", bundle, {**self.DESCRIPTOR, "id": bundle})
        meta = getattr(TextureLayers.load(tmp_path), layer)["naif-399"]
        assert build(meta)["tiles"]["id"] == bundle

    def test_displacement_pyramid_states_its_own_height_scale(self, tmp_path):
        self._write(
            tmp_path,
            "textures",
            "naif-499_displacement",
            {
                "id": "naif-499_displacement",
                "source": "https://example.com/dem",
                "organisation": "USGS",
                "type": "cylindrical_displacement",
                "displacement_bias_km": -8.2,
                "displacement_scale_km": 29.4,
                "exports": {"low": {}},
            },
        )
        self._write(
            tmp_path,
            "tiles",
            "naif-499_displacement",
            {
                **self.DESCRIPTOR,
                "id": "naif-499_displacement",
                "displacement_bias_km": -8.201,
                "displacement_scale_km": 65.535,
            },
        )

        meta = TextureLayers.load(tmp_path).displacement["naif-499"]
        block = displacement_block(meta)
        assert (block["bias_km"], block["scale_km"]) == (-8.2, 29.4)
        assert block["tiles"]["id"] == "naif-499_displacement"
        assert (block["tiles"]["bias_km"], block["tiles"]["scale_km"]) == (
            -8.201,
            65.535,
        )
        assert "null_km" not in block and "null_km" not in block["tiles"]

    def test_a_height_map_with_gaps_states_where_the_globe_stands(self):
        """A height of 0 is one too."""
        heights = {
            "id": "naif-501_displacement",
            "source": "https://example.com/dem",
            "organisation": "USGS",
            "type": "cylindrical_displacement",
            "displacement_bias_km": -3.1,
            "displacement_scale_km": 20.0,
            "null_km": 0,
        }
        block = displacement_block(heights | {"tiles": heights | self.DESCRIPTOR})
        assert (block["null_km"], block["tiles"]["null_km"]) == (0, 0)


class TestPatchObjectBundles:
    """The scoped systems run restates the surface-map blocks on the object
    bundles, which are the only copy for a body outside every system."""

    TEXTURE: ClassVar[dict[str, Any]] = {
        "id": "spkid-20000004",
        "source": "https://example.com/vesta",
        "organisation": "NASA",
        "type": "cylindrical",
    }
    HEIGHTS: ClassVar[dict[str, Any]] = {
        "id": "spkid-20000004_displacement",
        "source": "https://example.com/dtm",
        "organisation": "DLR",
        "type": "cylindrical_displacement",
        "displacement_bias_km": 200.0,
        "displacement_scale_km": 90.0,
        "exports": {"low": {}},
    }

    @staticmethod
    def _bundle(root, name: str, bodies: dict):
        path = root / "objects" / "__global__" / f"{name}.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(orjson.dumps(bodies), mtime=0))
        return path

    @staticmethod
    def _read(path) -> dict:
        return orjson.loads(gzip.decompress(path.read_bytes()))

    def test_blocks_are_restated_with_their_pyramids(self, tmp_path):
        vesta = {"id": "spkid-20000004", "map_texture_available": True, "name": "Vesta"}
        path = self._bundle(tmp_path, "a1", {"spkid-20000004": vesta})
        tiles = {**TestTilesBlock.DESCRIPTOR, "id": "spkid-20000004"}

        rewritten = patch_object_bundles(
            tmp_path,
            layers_of(
                {"spkid-20000004": {**self.TEXTURE, "tiles": tiles}},
                displacement={"spkid-20000004": self.HEIGHTS},
            ),
        )

        data = self._read(path)["spkid-20000004"]
        assert rewritten == 1
        assert data["name"] == "Vesta"
        assert data["texture"]["tiles"]["id"] == "spkid-20000004"
        assert data["displacement"]["scale_km"] == 90.0

    def test_bundle_already_current_is_not_rewritten(self, tmp_path):
        body = {
            "id": "spkid-20000004",
            "map_texture_available": True,
            "texture": texture_attribution(self.TEXTURE),
        }
        path = self._bundle(tmp_path, "a1", {"spkid-20000004": body})
        before = path.stat().st_mtime_ns
        assert (
            patch_object_bundles(tmp_path, layers_of({"spkid-20000004": self.TEXTURE}))
            == 0
        )
        assert path.stat().st_mtime_ns == before

    def test_block_of_a_map_that_is_gone_is_removed(self, tmp_path):
        body = {
            "id": "spkid-20000004",
            "displacement": displacement_block(self.HEIGHTS),
            "alternates": [{"id": "spkid-20000004_alt-old"}],
        }
        path = self._bundle(tmp_path, "a1", {"spkid-20000004": body})
        assert patch_object_bundles(tmp_path, layers_of()) == 1
        assert self._read(path)["spkid-20000004"] == {"id": "spkid-20000004"}

    def test_body_without_the_texture_flag_gets_no_texture_block(self, tmp_path):
        """The flag comes from the database, which this run does not restate."""
        path = self._bundle(
            tmp_path, "a1", {"spkid-20000004": {"id": "spkid-20000004"}}
        )
        assert (
            patch_object_bundles(tmp_path, layers_of({"spkid-20000004": self.TEXTURE}))
            == 0
        )
        assert "texture" not in self._read(path)["spkid-20000004"]

    def test_a_planet_entry_gets_every_texture_key(self, tmp_path):
        """As the star-objects export writes them. The block of a map that is
        gone is dropped."""
        planet = "x-5-b-1"
        glow = {
            "id": f"{planet}_glow",
            "source": "https://eyes.nasa.gov/apps/exo/",
            "organisation": "NASA",
            "type": "cylindrical_glow",
            "exports": {"low": {}},
        }
        texture = {**self.TEXTURE, "id": planet, "exports": {"low": {}}}
        layers = layers_of({planet: texture}, glow={planet: glow})
        stale = {"id": planet, "name": "P", "specular": {"id": f"{planet}_specular"}}
        path = self._bundle(tmp_path, "a1", {planet: stale})

        assert patch_object_bundles(tmp_path, layers) == 1
        blocks = layers.entry_blocks(planet)
        assert set(blocks) == {"map_texture_available", "tiers", "texture", "glow"}
        assert self._read(path)[planet] == {"id": planet, "name": "P", **blocks}


class TestSurfaceMaps:
    """The maps that the reader can choose, in the body's blocks and in the
    index."""

    MAGELLAN: ClassVar[dict[str, str]] = {"id": "probe-1", "instrument": "SAR"}
    SCALE: ClassVar[dict[str, Any]] = {
        "unit": "metre",
        "stops": [[-9000, "#682667"], [0, "#f3fe26"]],
    }

    @pytest.fixture
    def layers(self, tmp_path) -> TextureLayers:
        def seed(bundle: str, tree: str = "textures", **extra) -> None:
            meta = {
                "id": bundle,
                "source": "https://example.com",
                "organisation": "USGS",
                "type": "cylindrical",
                "exports": {"low": {}},
                **extra,
            }
            path = tmp_path / tree / bundle
            path.mkdir(parents=True)
            (path / "metadata.json").write_text(json.dumps(meta))

        seed("naif-301", observers=[{"id": "probe-5"}])
        seed("naif-499", distribution="site-only", observers=[{"id": "probe-2"}])
        seed(
            "naif-499",
            tree="tiles",
            tile_size=1024,
            max_level=3,
            version="v",
            observers=[{"id": "probe-3"}, {"id": "probe-2", "role": "partial"}],
        )
        seed("naif-499_alt-usgs", layer=None, observers=[{"group": "const-x"}])
        seed(
            "naif-499_layer-gedr",
            layer={"kind": "fields", "name": "emissivity", "scale": self.SCALE},
            observers=[self.MAGELLAN],
        )
        return TextureLayers.load(tmp_path)

    def test_a_layer_is_not_an_alternate(self, layers):
        blocks = layers.surface_blocks("naif-499")
        assert [b["id"] for b in blocks["alternates"]] == ["naif-499_alt-usgs"]
        assert blocks["layers"] == [
            {
                "id": "naif-499_layer-gedr",
                "tiers": ["low"],
                "map_type": "gedr",
                "kind": "fields",
                "name": "emissivity",
                "scale": self.SCALE,
                "source": "https://example.com",
                "organisation": "USGS",
                "type": "cylindrical",
                "observers": [self.MAGELLAN],
            }
        ]

    def test_observers_are_those_of_the_pyramid(self, layers):
        assert layers.map_blocks("naif-499")["texture"]["observers"] == [
            {"id": "probe-3"},
            {"id": "probe-2", "partial": True},
        ]
        assert layers.map_blocks("naif-301")["texture"]["observers"] == [
            {"id": "probe-5"}
        ]

    def test_the_index_lists_the_bodies_with_a_choice(self, layers):
        assert layers.selectable_maps({"naif-301", "naif-499"}) == {
            "naif-499": [
                {
                    "id": "naif-499",
                    "role": "default",
                    "observers": [
                        {"id": "probe-3"},
                        {"id": "probe-2", "partial": True},
                    ],
                    "distribution": "site-only",
                },
                {
                    "id": "naif-499_alt-usgs",
                    "role": "alternate",
                    "observers": [{"group": "const-x"}],
                },
                {
                    "id": "naif-499_layer-gedr",
                    "role": "layer",
                    "map_type": "gedr",
                    "kind": "fields",
                    "name": "emissivity",
                    "observers": [self.MAGELLAN],
                },
            ]
        }

    def test_the_index_leaves_out_a_layer_with_no_default(self, layers, caplog):
        assert layers.selectable_maps({"naif-301"}) == {}
        assert "naif-499_layer-gedr" in caplog.text
        caplog.clear()
        del layers.textures["naif-499"]
        assert layers.selectable_maps({"naif-499"}) == {}
        assert "naif-499_layer-gedr" in caplog.text

    def test_a_fallback_is_in_the_blocks_and_not_in_the_index(self, layers):
        layers.alternates["naif-499"][0]["fallback_only"] = True
        (alternate,) = layers.map_blocks("naif-499")["alternates"]
        assert alternate["fallback_only"] is True
        maps = layers.selectable_maps({"naif-499"})["naif-499"]
        assert [m["role"] for m in maps] == ["default", "layer"]
        del layers.instruments["naif-499"]
        assert layers.selectable_maps({"naif-499"}) == {}

    def test_a_flat_only_map_says_so(self, layers):
        assert "flat_only" not in layers.map_blocks("naif-499")["texture"]
        layers.textures["naif-499"]["flat_only"] = True
        assert layers.map_blocks("naif-499")["texture"]["flat_only"] is True

    def test_the_index_marks_an_impression(self, layers):
        layers.textures["naif-499"]["artist_impression"] = True
        default, alternate, _ = layers.selectable_maps({"naif-499"})["naif-499"]
        assert default["artist_impression"] is True
        assert "artist_impression" not in alternate

    def test_the_index_holds_the_served_bodies(self, layers, session, tmp_path):
        page = "x-5-b-1"
        for body_id in (page, "x-6-b-1", "naif-301"):
            layers.textures[body_id] = layers.textures["naif-301"] | {"id": body_id}
            layers.alternates[body_id] = layers.alternates["naif-499"]
        session.add_all(
            Object(
                id=f"naif-{naif_id}",
                naif_id=naif_id,
                object_type=ObjectType.planet,
                map_texture_available=naif_id == 499,
            )
            for naif_id in (301, 499)
        )
        session.flush()
        shapes = BodyRadii(literature_shapes())
        write_system_metadata(session, tmp_path, {}, shapes, {}, layers, {}, [page])
        index = orjson.loads((tmp_path / "surface-maps.json").read_bytes())
        assert set(index) == {"naif-499", page}

    def test_a_relief_layer_draws_from_the_height_map(self, layers):
        relief = {"kind": "relief", "name": "elevation", "scale": self.SCALE}
        heights = {
            "id": "naif-499_displacement",
            "source": "https://example.com/dem",
            "organisation": "USGS",
            "type": "cylindrical_displacement",
            "observers": [{"id": "probe-7"}],
            "layer": relief,
            "tiles": {"id": "naif-499_displacement"} | TestTilesBlock.DESCRIPTOR,
        }
        layers.displacement["naif-499"] = heights
        *_, block = layers.map_blocks("naif-499")["layers"]
        assert block == {
            "id": "naif-499_displacement",
            "from": "displacement",
            "map_type": "elevation",
            **relief,
            "source": "https://example.com/dem",
            "organisation": "USGS",
            "type": "cylindrical_displacement",
            "observers": [{"id": "probe-7"}],
        }
        assert layers.selectable_maps({"naif-499"})["naif-499"][-1] == {
            "id": "naif-499_displacement",
            "role": "layer",
            "map_type": "elevation",
            "kind": "relief",
            "name": "elevation",
            "observers": [{"id": "probe-7"}],
        }


class TestNightBlock:
    """night_block carries the export id, tiers, and attribution fields."""

    def test_carries_export_id_tiers_and_required_fields(self):
        meta = {
            "id": "naif-399_night",
            "source": "https://science.nasa.gov/earth/earth-observatory/earth-at-night/maps/",
            "organisation": "NASA",
            "type": "cylindrical_night_lights",
            "exports": {"low": {"size_bytes": 1}, "high": {"size_bytes": 1}},
        }
        block = night_block(meta)
        assert block["id"] == "naif-399_night"
        assert block["tiers"] == ["high", "low"]
        assert block["organisation"] == "NASA"
        assert block["type"] == "cylindrical_night_lights"
        assert "attribution" not in block
        assert "description" not in block

    def test_carries_optional_attribution_and_description(self):
        block = night_block(
            {
                "id": "naif-399_night",
                "source": "https://example.com",
                "organisation": "NASA",
                "type": "cylindrical_night_lights",
                "attribution": "NASA Earth Observatory — Black Marble 2016.",
                "description": "Emissive sibling.",
                "exports": {"low": {"size_bytes": 1}},
            }
        )
        assert block["attribution"].startswith("NASA Earth Observatory")
        assert block["description"] == "Emissive sibling."


class TestLoadNightMetadata:
    """The night layer strips the `_night` suffix and isolates the bundle."""

    def _seed(self, out_dir, body_dir_name: str, meta: dict) -> None:
        body = out_dir / "textures" / body_dir_name
        body.mkdir(parents=True)
        (body / "metadata.json").write_text(json.dumps(meta))

    def test_keys_by_host_body_id(self, tmp_path):
        self._seed(
            tmp_path,
            "naif-399_night",
            {"id": "naif-399_night", "type": "cylindrical_night_lights"},
        )
        result = TextureLayers.load(tmp_path).night
        assert set(result.keys()) == {"naif-399"}
        assert result["naif-399"]["id"] == "naif-399_night"

    def test_ignores_regular_texture_directories(self, tmp_path):
        self._seed(tmp_path, "naif-499", {"id": "naif-499", "type": "cylindrical"})
        assert TextureLayers.load(tmp_path).night == {}

    def test_missing_textures_dir_returns_empty(self, tmp_path):
        assert TextureLayers.load(tmp_path).night == {}


class TestTextureLayers:
    """The texture keys of an exoplanet with an artist's impression, read by
    page id from the bundles."""

    PLANET = "x-558442032-b-4"

    def _seed(self, out_dir, bundle: str, type_: str, **extra) -> None:
        body = out_dir / "textures" / bundle
        body.mkdir(parents=True)
        meta = {
            "id": bundle,
            "source": "https://eyes.nasa.gov/apps/exo/",
            "organisation": "NASA",
            "license": "Public domain",
            "type": type_,
            "artist_impression": True,
            "exports": {"low": {"size_bytes": 1}},
            **extra,
        }
        (body / "metadata.json").write_text(json.dumps(meta))

    def test_blocks_hold_the_map_and_its_siblings(self, tmp_path):
        self._seed(tmp_path, self.PLANET, "cylindrical")
        self._seed(tmp_path, f"{self.PLANET}_alt-eyes", "cylindrical")
        self._seed(tmp_path, f"{self.PLANET}_glow", "cylindrical_glow")
        self._seed(tmp_path, f"{self.PLANET}_specular", "cylindrical_specular")
        self._seed(
            tmp_path,
            f"{self.PLANET}_clouds",
            "clouds_overlay",
            tiers=["low"],
            frames=["static"],
        )
        blocks = TextureLayers.load(tmp_path).blocks(self.PLANET)
        assert set(blocks) == {
            "tiers",
            "texture",
            "alternates",
            "clouds",
            "specular",
            "glow",
        }
        assert blocks["tiers"] == ["low"]
        assert blocks["alternates"][0]["id"] == f"{self.PLANET}_alt-eyes"
        assert blocks["glow"]["id"] == f"{self.PLANET}_glow"
        assert blocks["glow"]["type"] == "cylindrical_glow"
        assert blocks["clouds"]["frames"] == ["static"]
        for key in ("texture", "clouds", "specular", "glow"):
            assert blocks[key]["artist_impression"] is True
        assert blocks["alternates"][0]["artist_impression"] is True

    def test_the_fields_are_the_layers(self):
        names = [name for name, _ in layers_of().items()]
        siblings = TextureLayers.SIBLINGS
        assert names == ["textures", "alternates", "instruments", *siblings]

    def test_a_body_with_no_bundle_has_no_blocks(self, tmp_path):
        self._seed(tmp_path, self.PLANET, "cylindrical")
        assert TextureLayers.load(tmp_path).blocks("x-1-b-1") == {}

    def test_the_glow_is_no_surface_map(self, tmp_path):
        self._seed(tmp_path, self.PLANET, "cylindrical")
        self._seed(tmp_path, f"{self.PLANET}_glow", "cylindrical_glow")
        assert set(load_texture_metadata(tmp_path)) == {self.PLANET}
        assert set(TextureLayers.load(tmp_path).glow) == {self.PLANET}

    def test_a_real_map_carries_no_flag(self):
        meta = {"source": "s", "organisation": "NASA", "type": "cylindrical"}
        assert "artist_impression" not in texture_attribution(meta)
        flagged = texture_attribution(meta | {"artist_impression": None})
        assert "artist_impression" not in flagged


class TestSkyboxBlock:
    """The skybox block names the starless cube once that bundle is ingested."""

    _SKYBOX: ClassVar[dict] = {
        "id": "stars",
        "type": "cubemap_skybox",
        "encoding": "webp",
        "frame": "j2000",
        "faces": ["px", "nx", "py", "ny", "pz", "nz"],
        "tiers": ["low", "high"],
        "tier_face_size": {"low": 2048, "high": 4096},
        "exposure": 4.0,
        "source": "https://svs.gsfc.nasa.gov/4851/",
        "organisation": "NASA",
    }
    _STARLESS: ClassVar[dict] = {
        **_SKYBOX,
        "id": "stars_starless",
        "type": "cubemap_starless",
        "tiers": ["glow"],
        "tier_face_size": {"glow": 256},
    }

    def _seed(self, out_dir, name: str, meta: dict) -> None:
        body = out_dir / "textures" / name
        body.mkdir(parents=True)
        (body / "metadata.json").write_text(json.dumps(meta))

    def test_names_the_starless_cube(self, tmp_path):
        self._seed(tmp_path, "stars", self._SKYBOX)
        self._seed(tmp_path, "stars_starless", self._STARLESS)
        meta = load_skybox_metadata(tmp_path)
        assert meta is not None
        assert skybox_block(meta)["starless"] == {
            "id": "stars_starless",
            "tiers": ["glow"],
            "tier_face_size": {"glow": 256},
        }

    def test_without_the_starless_bundle(self, tmp_path):
        self._seed(tmp_path, "stars", self._SKYBOX)
        meta = load_skybox_metadata(tmp_path)
        assert meta is not None
        assert "starless" not in skybox_block(meta)

    def test_states_the_exposure_of_the_faces(self, tmp_path):
        """A reader takes the faces back to the light of the star map by it."""
        self._seed(tmp_path, "stars", {**self._SKYBOX, "exposure": 2.5})
        meta = load_skybox_metadata(tmp_path)
        assert meta is not None
        assert skybox_block(meta)["exposure"] == 2.5

    def test_no_skybox(self, tmp_path):
        self._seed(tmp_path, "stars_starless", self._STARLESS)
        assert load_skybox_metadata(tmp_path) is None

    def test_names_the_tile_pyramid(self, tmp_path):
        """The star map's pyramid, with the curve that its tiles hold."""
        self._seed(tmp_path, "stars", self._SKYBOX)
        tiles_dir = tmp_path / "tiles" / "stars"
        tiles_dir.mkdir(parents=True)
        descriptor = {
            "id": "stars",
            "source": "https://svs.gsfc.nasa.gov/4851/",
            "organisation": "NASA",
            "license": "Public domain",
            "type": "cubemap_skybox",
            "version": "0123456789",
            "tile_size": 1024,
            "max_level": 5,
            "light_gamma": 4.0,
            "levels": [],
        }
        (tiles_dir / "metadata.json").write_text(json.dumps(descriptor))
        meta = load_skybox_metadata(tmp_path)
        assert meta is not None
        assert skybox_block(meta)["tiles"] == {
            "id": "stars",
            "tile_size": 1024,
            "max_level": 5,
            "version": "0123456789",
            "source": "https://svs.gsfc.nasa.gov/4851/",
            "organisation": "NASA",
            "light_gamma": 4.0,
            "license": "Public domain",
        }

    def test_without_the_tile_pyramid(self, tmp_path):
        self._seed(tmp_path, "stars", self._SKYBOX)
        meta = load_skybox_metadata(tmp_path)
        assert meta is not None
        assert "tiles" not in skybox_block(meta)


class TestLoadOrientation:
    """The orientation table merges three disjoint publishers into one dict, so
    every record has to say which one it came from."""

    _HEADER = (
        "naif_id,pole_ra_0,pole_ra_1,pole_dec_0,pole_dec_1,w0,w1,w2\n"
        "{naif},10,0,20,0,30,40,0\n"
    )

    def _download_dir(self, tmp_path, *, pck=None, damit=None):
        tables = tmp_path / "derived" / "position" / "tables"
        tables.mkdir(parents=True)
        if pck is not None:
            (tables / "orientation.csv").write_text(self._HEADER.format(naif=pck))
        models = tmp_path / "derived" / "models"
        models.mkdir(parents=True)
        if damit is not None:
            (models / "damit_orientation.csv").write_text(
                self._HEADER.format(naif=damit)
            )
        return tmp_path

    def test_each_set_is_tagged(self, tmp_path):
        result = load_orientation(self._download_dir(tmp_path, pck=599, damit=2000021))
        assert result[599]["source"] == "pck"
        assert result[2000021]["source"] == "lightcurve"
        # Chariklo, from the occultation literature, with its paper attached.
        assert result[2010199]["source"] == "occultation"
        assert result[2010199]["reference"]["url"].startswith("https://doi.org/")

    def test_pck_wins_and_keeps_its_own_tag(self, tmp_path):
        # Same body in both tables: the PCK record must not inherit the DAMIT
        # label, or a visited asteroid would credit DAMIT for a NAIF pole.
        result = load_orientation(
            self._download_dir(tmp_path, pck=2000433, damit=2000433)
        )
        assert result[2000433]["source"] == "pck"

    def test_numeric_fields_survive_the_tag(self, tmp_path):
        (record,) = [
            r
            for naif, r in load_orientation(
                self._download_dir(tmp_path, pck=599)
            ).items()
            if naif == 599
        ]
        assert record["pole_ra_0"] == 10.0
        assert record["w1"] == 40.0


class TestSystemRadii:
    """A body's mesh takes the size that its panel shows."""

    def test_kerberos_takes_the_paper_not_the_placeholder(
        self, session: Session, tmp_path
    ):
        session.add_all(
            [
                Object(id="naif-0", naif_id=0, object_type=ObjectType.barycenter),
                Object(
                    id="naif-9",
                    naif_id=9,
                    object_type=ObjectType.barycenter,
                    parent_id="naif-0",
                ),
                Object(
                    id="naif-904",
                    naif_id=904,
                    object_type=ObjectType.moon,
                    parent_id="naif-9",
                ),
            ]
        )
        session.flush()
        write_system_metadata(
            session,
            tmp_path,
            {},
            BodyRadii(literature_shapes()),
            {},
            layers_of(),
            {},
            [],
        )
        pluto = orjson.loads((tmp_path / "systems" / "naif-9.json").read_bytes())
        assert pluto["naif-904"]["radii"] == {"a": 9.5, "b": 5.0, "c": 4.5}
