"""Manifest-field validation for the spacecraft model processor."""

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from space_map_data.ingest.providers.models import bundle, conversion, processor
from space_map_data.ingest.providers.models.config import license_distribution
from space_map_data.ingest.providers.models.metadata import convertible_files
from space_map_data.ingest.providers.models.processor import (
    MissingCreditError,
    ModelProcessor,
    _validated_frame_map,
    ships_low,
)


class TestShipsLow:
    """A low tier ships only at half the high's bytes or less."""

    def _pair(self, tmp_path, high: int, low: int) -> tuple[Path, Path]:
        (tmp_path / "high.glb").write_bytes(b"x" * high)
        (tmp_path / "low.glb").write_bytes(b"x" * low)
        return tmp_path / "high.glb", tmp_path / "low.glb"

    def test_half_ships(self, tmp_path):
        assert ships_low(*self._pair(tmp_path, 100, 50))

    def test_more_than_half_does_not(self, tmp_path):
        assert not ships_low(*self._pair(tmp_path, 100, 51))


class TestValidatedFrameMap:
    """`frame_map` must be 1–2 well-formed axis pairs or be dropped whole."""

    def test_absent(self):
        assert _validated_frame_map({}, "s") is None

    def test_single_pair(self):
        assert _validated_frame_map({"frame_map": {"+y": "+z"}}, "s") == {"+y": "+z"}

    def test_two_pairs(self):
        fm = {"+y": "-z", "+z": "-y"}
        assert _validated_frame_map({"frame_map": fm}, "s") == fm

    def test_invalid_axis_dropped(self):
        assert _validated_frame_map({"frame_map": {"+y": "up"}}, "s") is None

    def test_not_a_mapping(self):
        assert _validated_frame_map({"frame_map": "+y"}, "s") is None

    def test_too_many_pairs(self):
        fm = {"+x": "+x", "+y": "+z", "+z": "-y"}
        assert _validated_frame_map({"frame_map": fm}, "s") is None

    def test_parallel_model_axes(self):
        assert (
            _validated_frame_map({"frame_map": {"+y": "+z", "-y": "+x"}}, "s") is None
        )

    def test_parallel_body_axes(self):
        assert (
            _validated_frame_map({"frame_map": {"+x": "+z", "+y": "-z"}}, "s") is None
        )


class TestBusModelExcludes:
    """`model_excludes` drops a craft from the bus mesh, not from the bus group."""

    @staticmethod
    def _processor():
        p = ModelProcessor.__new__(ModelProcessor)
        p._norads_by_bus = {"ssl-1300": [23051, 25913]}
        p._satcat_norad_to_object_id = {23051: "o-goes8", 25913: "o-echo5"}
        return p

    @staticmethod
    def _spec():
        return SimpleNamespace(slug="ssl-1300", model_excludes=(23051,))

    def test_membership_keeps_the_excluded_craft(self):
        ids = self._processor()._bus_object_ids(self._spec(), {"o-goes8", "o-echo5"})
        assert ids == ["o-goes8", "o-echo5"]

    def test_mesh_drops_the_excluded_craft(self):
        ids = self._processor()._bus_object_ids(
            self._spec(), {"o-goes8", "o-echo5"}, for_model=True
        )
        assert ids == ["o-echo5"]


class TestConvertibleFiles:
    """A candidate needs a convertible type and no `exclude` marker."""

    def test_keeps_convertible_types(self):
        files = [{"path": "a.glb", "type": "glb"}, {"path": "b.blend", "type": "blend"}]
        assert convertible_files(files) == files

    def test_drops_unconvertible_types(self):
        assert convertible_files([{"path": "a.lwo", "type": "lwo"}]) == []

    def test_drops_excluded_file(self):
        files = [
            {"path": "deployed.glb", "type": "glb"},
            {"path": "stowed.glb", "type": "glb", "exclude": True},
        ]
        assert [f["path"] for f in convertible_files(files)] == ["deployed.glb"]


class TestLicenseDistribution:
    """A licence that bars commercial reuse puts its mesh behind the tier."""

    def test_non_commercial_licences(self):
        assert license_distribution("CC BY-NC 4.0") == "non-commercial"
        assert license_distribution("CC BY-NC-SA 4.0") == "non-commercial"

    def test_open_licences(self):
        for license in ("CC BY 4.0", "CC BY-SA 3.0 IGO", "CC0 1.0", "Public domain"):
            assert license_distribution(license) is None

    def test_no_licence_on_record(self):
        assert license_distribution(None) is None

    def test_letters_inside_a_word_are_not_the_element(self):
        assert license_distribution("ESA Standard Licence, NCAR data") is None


class TestCatalogByTier:
    """Each tier says who may serve it, since the two can differ in author."""

    @staticmethod
    def _tiers(high: dict, low: dict) -> dict[str, dict]:
        p = ModelProcessor.__new__(ModelProcessor)
        p._yaml_docs = []
        p._catalog_downloaded_at = {}
        return p._catalog_by_tier(Path("merged.yaml"), high, low)

    def test_a_file_with_no_one_to_credit_is_refused(self):
        file = {"path": "manual/x.glb", "source": "Somewhere", "license": "MIT"}
        with pytest.raises(MissingCreditError, match="'Somewhere' is not in"):
            self._tiers(file, file)

    def test_a_file_with_no_source_is_refused(self):
        with pytest.raises(MissingCreditError, match="has no source"):
            self._tiers({"path": "x.glb"}, {"path": "x.glb"})

    def test_a_non_commercial_tier_is_marked_and_an_open_one_is_not(self):
        tiers = self._tiers(
            {
                "path": "mir.glb",
                "source": "Sketchfab",
                "attribution": "tashtego / Sketchfab",
                "license": "CC BY-NC 4.0",
            },
            {"path": "Mir.glb", "source": "NASA-3D-Resources"},
        )
        assert tiers["high"]["distribution"] == "non-commercial"
        assert "distribution" not in tiers["low"]


class TestTierSpan:
    """Each tier carries its own mesh's span, since the two can be different
    meshes: the full LM's high tier has its pads on the box's diagonals, its
    NASA low tier on the axes."""

    @staticmethod
    def _processor():
        p = ModelProcessor.__new__(ModelProcessor)
        p._satcat_norad_to_object_id = {}
        return p

    @staticmethod
    def _pick(tmp_path: Path, name: str, **file):
        glb = tmp_path / name
        glb.write_bytes(b"glb")
        cached = SimpleNamespace(
            file_id=name, source_sha256="0", pose_frame=None, source_type="glb"
        )
        return glb, ({"path": name, **file}, cached)

    def _metadata(self, tmp_path: Path, high_span, low_span) -> dict:
        p = self._processor()
        high_glb, high = self._pick(tmp_path, "high.glb", scale_meters=high_span)
        low_glb, low = self._pick(tmp_path, "low.glb", scale_meters=low_span)
        exports = {
            "high": p._tier_record(high_glb, high, {}),
            "low": p._tier_record(low_glb, low, {}),
        }
        return p._prod_payload(slug="lm", entry={}, exports=exports)

    def test_each_tier_carries_its_own_span(self, tmp_path):
        meta = self._metadata(tmp_path, 6.9, 9.4)
        assert meta["exports"]["high"]["scale_meters"] == 6.9
        assert meta["exports"]["low"]["scale_meters"] == 9.4

    def test_an_unmeasured_file_gives_its_tier_no_span(self, tmp_path):
        meta = self._metadata(tmp_path, None, 9.4)
        assert "scale_meters" not in meta["exports"]["high"]

    def test_a_picked_files_span_invalidates_the_bundle(self, tmp_path):
        p = self._processor()
        _, high = self._pick(tmp_path, "high.glb", scale_meters=6.9)
        _, low = self._pick(tmp_path, "low.glb", scale_meters=9.4)
        _, relabelled = self._pick(tmp_path, "low.glb", scale_meters=9.5)
        catalog = {"high": {}, "low": {}}
        before = p._cap_hash([high, low], high, low, catalog, {}, True)
        after = p._cap_hash([high, relabelled], high, relabelled, catalog, {}, True)
        assert before != after

    def test_a_stored_record_of_the_same_inputs_is_unchanged(
        self, tmp_path, monkeypatch
    ):
        p = self._processor()
        _, high = self._pick(tmp_path, "high.glb", scale_meters=6.9)
        catalog = {"high": {"source": "NASA"}, "low": {"source": "NASA"}}
        entry = {"slug": "lm", "frame_map": {"+X": "+Z"}}
        key = p._cap_hash([high], high, high, catalog, entry, False)
        stored = tmp_path / "metadata.json"
        stored.write_text(json.dumps({"invalidation": key}))
        monkeypatch.setattr(processor, "_sidecar_path", lambda slug: stored)
        monkeypatch.setattr(bundle, "is_intact", lambda out_dir, tiers: True)
        assert p._sidecar_says_unchanged("lm", key)
        assert not p._sidecar_says_unchanged("lm", key | {"schema": -1})


class TestOptimizeSpecularGlossiness:
    """three.js draws a ``KHR_materials_pbrSpecularGlossiness`` mesh all white,
    so its materials are converted before the optimiser runs."""

    @pytest.mark.parametrize(
        ("extensions", "steps"),
        [
            (["KHR_materials_pbrSpecularGlossiness"], ["metalrough", "optimize"]),
            (["KHR_materials_unlit"], ["optimize"]),
        ],
    )
    def test_steps(self, tmp_path, monkeypatch, extensions, steps):
        def glb(path, used):
            body = json.dumps({"asset": {}, "extensionsUsed": used}).encode()
            body += b" " * (-len(body) % 4)
            path.write_bytes(
                struct.pack("<4sII", b"glTF", 2, 20 + len(body))
                + struct.pack("<II", len(body), 0x4E4F534A)
                + body
            )
            return path

        ran = []

        def run(cmd, **_):
            ran.append(cmd[1:4])
            glb(Path(cmd[3]), [])

        monkeypatch.setattr(conversion, "_gltf_transform_cmd", lambda: ["gltf"])
        monkeypatch.setattr(conversion.subprocess, "run", run)
        src, dst = glb(tmp_path / "a.glb", extensions), tmp_path / "out.glb"
        conversion.gltf_transform_optimize(src, dst, tier="high")
        assert [step for step, _, _ in ran] == steps
        assert ran[0][1] == str(src)
        assert ran[-1][2] == str(dst)
        assert {p.name for p in tmp_path.iterdir()} == {"a.glb", "out.glb"}
