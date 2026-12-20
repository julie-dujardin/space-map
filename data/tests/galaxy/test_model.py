import json
from types import SimpleNamespace

import numpy as np
import pytest

from space_map_data.export.extrasolar import container
from space_map_data.export.glow import model_payload
from space_map_data.galaxy import (
    build,
    calibrate,
    clouds,
    geometry,
    light,
    model,
    photometry,
    sources,
    volumes,
)
from space_map_data.galaxy.geometry import R0, Z0
from space_map_data.galaxy.volumes import Box, block_mean
from space_map_data.glow import colour
from space_map_data.glow import light as glow_light


class TestGeometry:
    """The frame, the warp, the arms and the dust shape."""

    def test_the_sun_is_at_r0_and_azimuth_zero(self):
        R, beta, Z = geometry.galactocentric(np.zeros(1), np.zeros(1), np.zeros(1))
        assert R[0] == pytest.approx(R0)
        assert beta[0] == pytest.approx(0.0)
        assert Z[0] == pytest.approx(Z0)

    def test_azimuth_grows_toward_rotation(self):
        _, beta, _ = geometry.galactocentric(
            np.array([R0]), np.array([1000.0]), np.zeros(1)
        )
        assert beta[0] == pytest.approx(np.pi / 2)

    def test_warp_starts_at_its_radius_and_rises_north_toward_l_90(self):
        inside = geometry.warp_height(np.array([9000.0]), np.array([1.5]))
        north = geometry.warp_height(np.array([15000.0]), np.radians([107.4]))
        south = geometry.warp_height(np.array([15000.0]), np.radians([-72.6]))
        assert inside[0] == 0.0
        assert north[0] > 0 > south[0]

    def test_arm_field_is_one_on_a_ridge_and_never_more(self):
        arm = next(a for a in geometry.ARMS if a.name == "Perseus" and not a.drimmel)
        ridge = np.exp(arm.lnr(np.array([60.0])))
        field = geometry.arm_field(ridge, np.radians([60.0]))
        assert field[0] == pytest.approx(1.0, abs=1e-3)
        R = np.linspace(1000, 20000, 400)
        beta = np.linspace(-np.pi, np.pi, 400)
        assert geometry.arm_field(R, beta).max() <= 1.0 + 1e-9

    def test_drimmel_holds_the_third_and_fourth_quadrants(self):
        zone = geometry.d25_zone(np.radians([-45.0, 60.0, 180.0]))
        assert zone[0] == pytest.approx(1.0)
        assert zone[1] == pytest.approx(0.0)
        assert zone[2] == pytest.approx(0.0)

    def test_far_side_contrast_keeps_the_mean(self):
        R = np.full(2000, 6000.0)
        beta = np.linspace(-np.pi, np.pi, 2000, endpoint=False)
        X = -R * np.cos(beta)
        far = X > 2000
        x = X + R0
        flat, mean = geometry.contrasted_arms(x, R, beta, far_side=0.0)
        drawn, _ = geometry.contrasted_arms(x, R, beta, far_side=1.0)
        assert np.allclose(flat[far], mean[far])
        assert drawn[far].std() > flat[far].std()

    def test_dust_shape_falls_with_height_and_has_a_hole(self):
        z = np.array([-Z0, 500.0 - Z0])
        at = geometry.dust_shape(np.array([0.0, 0.0]), np.zeros(2), z)
        assert at[1] < at[0]
        hole = geometry.dust_shape(
            np.array([R0, R0 - 4000.0]), np.zeros(2), -np.full(2, Z0)
        )
        assert hole[0] < hole[1]


class TestPhotometry:
    def test_colour_relations_invert(self):
        bp_rp = np.array([0.5, 0.8, 1.2, 1.6])
        assert np.allclose(
            photometry.bp_rp_of_b_v(photometry.b_minus_v(bp_rp)), bp_rp, atol=2e-3
        )
        assert np.allclose(
            photometry.bp_rp_of_r_h(photometry.r_minus_h(bp_rp)), bp_rp, atol=2e-3
        )

    def test_display_colour_inverts(self):
        bp_rp = np.array([0.0, 0.8, 1.5])
        back = photometry.bp_rp_of_display(photometry.display(bp_rp))
        assert np.allclose(back, bp_rp, atol=0.02)


def _grid_integral(shape, half, step):
    axis = np.arange(-half, half, step) + step / 2
    x, y, z = np.meshgrid(axis + R0, axis, axis - Z0, indexing="ij")
    return shape(x.ravel(), y.ravel(), z.ravel()).sum() * step**3


class TestShapes:
    """Each shape holds unit light, so its flux is its total."""

    def test_bulge_integrates_to_one(self):
        assert _grid_integral(model.bulge_shape, 6000.0, 60.0) == pytest.approx(
            1.0, rel=0.01
        )

    def test_nuclear_disc_integrates_to_one(self):
        step, axis = 10.0, np.arange(-1500.0, 1500.0, 10.0) + 5.0
        x, y = np.meshgrid(axis + R0, axis, indexing="ij")
        z = np.arange(-400.0, 400.0, 1.0) + 0.5 - Z0
        face = sum(
            model.nsd_shape(x.ravel(), y.ravel(), np.full(x.size, h)).sum() for h in z
        )
        assert face * step * step == pytest.approx(1.0, rel=0.01)

    def test_bar_planform_is_normalised(self):
        step, axis = 20.0, np.arange(-7000.0, 7000.0, 20.0) + 10.0
        x, y = np.meshgrid(axis + R0, axis, indexing="ij")
        total = model.bar_planform(x.ravel(), y.ravel()).sum() * step * step
        assert total == pytest.approx(model.bar_planform_integral(), rel=0.01)

    @pytest.fixture
    def lmc(self, monkeypatch):
        # The integral holds wherever the cloud sits, so the LVDB file is not needed.
        row = sources.CloudRow(80.89, -69.76, 49_590.0, -18.1, 2700.0, "test", 0.4)
        monkeypatch.setattr(sources, "lvdb_cloud", lambda _key: row)
        clouds.lmc_frame.cache_clear()
        yield
        clouds.lmc_frame.cache_clear()

    def test_lmc_integrates_to_one(self, lmc):
        centre = clouds.lmc_frame()[0]
        step = 200.0
        axis = np.arange(-15000.0, 15000.0, step) + step / 2
        x, y, z = np.meshgrid(*(axis + c for c in centre), indexing="ij")
        total = clouds.lmc_shape(x.ravel(), y.ravel(), z.ravel()).sum() * step**3
        assert total == pytest.approx(1.0, rel=0.05)


class TestCalibration:
    def test_split_keeps_the_light_of_lian_rings(self):
        edges = np.arange(18) * 1000.0
        areas = np.pi * np.diff(edges**2)
        lian = 100.0 * np.exp(-np.arange(17) / 3.0) + 50.0 * np.exp(
            -np.arange(17) * 2.0
        )
        bulge = np.exp(-np.arange(17) * 1.5)
        bulge /= (bulge * areas).sum()
        bars = np.zeros(17)
        bars[2:5] = 1.0
        bars /= (bars * areas).sum()
        lb, lbar, _, disc = calibrate.split_centre(lian, areas, bulge, bars)
        total = disc + lb * bulge + lbar * bars
        outer = np.arange(17) >= calibrate.BULGE_RINGS
        assert np.allclose(total[outer], lian[outer])
        inner = ~outer
        assert (total * areas)[inner].sum() == pytest.approx(
            (lian * areas)[inner].sum()
        )
        assert (disc >= 0).all()


class TestVolumes:
    def test_texture_coordinates_of_voxel_centres(self):
        box = Box((1000.0, 1000.0, 3000.0), (4, 4, 8), 150.0)
        edges = box.edges(2)
        middle = 0.5 * (edges[1:] + edges[:-1])
        w = box.texture_of_height(middle)
        assert np.all((w > np.arange(8) / 8) & (w < (np.arange(8) + 1) / 8))
        assert box.texture_of_height(np.array([3000.0]))[0] == pytest.approx(1.0)

    def test_block_mean_keeps_the_light(self):
        box = Box((1000.0, 1000.0, 3000.0), (4, 4, 8), 150.0)
        rng = np.random.default_rng(1)
        volume = rng.random((4, 4, 8, 3)).astype(np.float32)
        low = block_mean(volume, box)
        high_light = (volume * box.heights[None, None, :, None]).sum()
        low_light = (low * box.halved().heights[None, None, :, None]).sum() * 4
        assert low_light == pytest.approx(high_light, rel=1e-5)


class TestColourTable:
    def test_weights_sum_to_one_and_rows_too(self):
        rng = np.random.default_rng(2)
        points = rng.uniform(-60000, 60000, (5000, 3)) + np.array([R0, 0, 0])
        index, weight = light.table_weights(points)
        assert np.allclose(weight.sum(axis=1), 1.0)
        assert index.max() < light.TABLE_SIZE
        rgb = rng.random((5000, 3))
        table = light.colour_table(points, rgb)
        assert np.allclose(table.sum(axis=1), 1.0)


class TestFainterTable:
    """The share of the column's light in stars fainter than a cut."""

    @staticmethod
    def table(bright, faint):
        histogram = calibrate.spliced(np.asarray(bright), np.asarray(faint))
        return calibrate.fainter_table(histogram)

    def test_it_falls_from_all_the_light_to_none(self):
        from space_map_data.glow import form

        bins = len(form.curve_points()) - 1
        light = np.zeros((bins, 3))
        light[form.curve_bin(np.array([-2.0, 2.0, 6.0]))] = (1.0, 2.0, 3.0)
        share = np.array(self.table(light, light)["share"])
        magnitudes = np.array(self.table(light, light)["magnitudes"])
        assert np.allclose(share[magnitudes <= -4], 1.0)
        assert np.allclose(share[magnitudes >= 8], 0.0)
        assert np.all(np.diff(share, axis=0) <= 1e-12)
        # Half way between the stars at 2 and 6: one third of the light is fainter.
        assert share[magnitudes == 4.0][0] == pytest.approx([1 / 3] * 3)

    def test_the_faint_stars_come_from_the_column_and_the_bright_from_the_wide_one(
        self,
    ):
        from space_map_data.glow import form

        bins = len(form.curve_points()) - 1
        bright, faint = np.zeros((bins, 3)), np.zeros((bins, 3))
        at = form.curve_bin(np.array([0.0, 8.0]))
        bright[at] = 1.0
        faint[at] = 3.0
        out = self.table(bright, faint)
        share = np.array(out["share"])[np.array(out["magnitudes"]) == 4.0][0]
        # The wide cylinder's star at 0 against the column's star at 8.
        assert share == pytest.approx([0.75] * 3)
        assert out["faint_from_m0"] == calibrate.FAINT_FROM_M0

    def test_the_column_total_times_the_share_is_the_column_s_faint_light(
        self, tmp_path
    ):
        """The model is scaled to the column's total, so that total must be the one
        the share divides by. The column holds a bright star of its own, at another
        density per pc^2 than the wide cylinder's bright stars."""
        rows = [
            # x, y, z, M, BP-RP, column, weight
            (0.0, 100.0, 0.0, 0.0, 0.8, 0.0, 1.0),
            (0.0, 200.0, 0.0, 8.0, 1.2, 0.0, 30.0),
            (500.0, 0.0, 0.0, 0.0, -0.3, 0.0, 4.0),
            (0.0, -800.0, 0.0, 8.0, 1.2, 0.0, 99.0),
            # A thick-disc star, in neither cylinder.
            (0.0, 0.0, 2200.0, 4.0, 1.0, 0.0, 1.0),
        ]
        path = tmp_path / "sample.npy"
        np.save(path, np.array(rows, np.float32))
        column = calibrate.catalogue_column(path)
        fainter = column["fainter"]
        share = np.array(fainter["share"])[np.array(fainter["magnitudes"]) == 6.0][0]
        faint = np.array(column["column_rgb_per_pc2"]) * share
        flux = glow_light.star_flux(
            np.array([8.0]), colour.star_colours(np.array([1.2])), np.zeros(1)
        )[0]
        area = np.pi * calibrate.COLUMN_RADIUS_PC**2
        assert faint == pytest.approx(30.0 * flux / area, rel=1e-5)
        wide = np.pi * calibrate.SHARE_RADIUS_PC**2
        g = (5.0 / wide) + 30.0 * 10.0**-3.2 / area
        assert column["column_g_per_pc2"] == pytest.approx(g, rel=1e-5)


class TestModelFile:
    def test_order_is_x_fastest(self):
        bits = np.zeros((4, 2, 2), np.uint16)
        bits[1, 0, 0] = 1
        bits[0, 1, 0] = 2
        bits[0, 0, 1] = 3
        decoded = container.decode(model_payload(bits, 2, "low"))
        texels = decoded.numpy("texels")
        assert texels[1] == 1 and texels[4] == 2 and texels[8] == 3


class TestRounding:
    def test_rounding_keeps_values_within_its_step(self):
        from space_map_data.galaxy.build import rounded_bits
        from space_map_data.glow import encode

        values = np.geomspace(1e-4, 3e4, 1000)
        bits = rounded_bits(encode.half_bits(values), 7)
        back = encode.bits_to_values(bits)
        assert np.all(np.abs(back / values - 1) <= 2.0**-8 + 2.0**-11)
        assert np.all(np.isfinite(back))


class TestBuildRecords:
    """Each step of the model build refuses what another run wrote."""

    @pytest.fixture
    def run(self, tmp_path, monkeypatch):
        glow, out = tmp_path / "glow", tmp_path / "model"
        glow.mkdir()
        out.mkdir()
        inner = Box((1000.0, 1000.0, 300.0), (4, 4, 4), 50.0)
        outer = Box((4000.0, 4000.0, 4000.0), (4, 4, 4))
        monkeypatch.setattr(
            volumes,
            "TIERS",
            {
                "high": {"inner": inner, "outer": outer},
                "low": {"inner": inner.halved(), "outer": outer.halved()},
            },
        )
        flat = SimpleNamespace(rgb=lambda x, y, z, names: np.ones((len(x), 3)))
        monkeypatch.setattr(build, "Model", SimpleNamespace(load=lambda *_: flat))
        (out / calibrate.CALIBRATION).write_text(json.dumps({"fit": 1}))
        (out / calibrate.COLUMN).write_text(json.dumps({"column": 1}))
        return out, glow

    @staticmethod
    def steps(out, glow, *names: str) -> None:
        for name in names:
            if name == "bake":
                build.build_bake(out, glow, 1.0, 1)
            else:
                getattr(build, f"build_{name}")(out, glow, 1.0)

    def test_missing_maps_stop_separate_bake(self, run, monkeypatch):
        out, glow = run
        monkeypatch.setattr(build.cloud_maps, "available", lambda: False)
        with pytest.raises(FileNotFoundError, match="both Magellanic maps"):
            build.build_bake(out, glow, 1.0, separate_clouds=True)
        assert not list(out.glob("bake.*"))

    @pytest.mark.parametrize("separate", [False, True])
    def test_cloud_layout(self, run, monkeypatch, separate):
        out, glow = run
        monkeypatch.setattr(build.cloud_maps, "available", lambda: True)
        seen = []

        def sample(box, read, channels, workers):
            return read(np.zeros((np.prod(box.size), 3))).reshape(*box.size, 3)

        def rgb(x, y, z, names):
            seen.append(names)
            return np.ones((len(x), 3))

        monkeypatch.setattr(volumes, "bake", sample)
        monkeypatch.setattr(build.Model, "load", lambda *_: SimpleNamespace(rgb=rgb))
        if separate:
            build.build_bake(out, glow, 1.0, separate_clouds=True)
        else:
            build.build_bake(out, glow, 1.0)
        expected = tuple(
            key for key in build.COMPONENTS if not separate or key not in ("lmc", "smc")
        )
        assert seen == [expected, expected]
        self.steps(out, glow, "light", "encoded")
        assert build.read_encoding(out)["separate_clouds"] is separate

    @pytest.mark.parametrize(
        "flag",
        [
            {},
            {"separate_clouds": None},
            {"separate_clouds": "false"},
            {"separate_clouds": 0},
        ],
    )
    def test_invalid_layout(self, run, flag):
        out, glow = run
        self.steps(out, glow, "bake", "light")
        path = out / build.BAKE_FILE
        bake = json.loads(path.read_text())
        del bake["separate_clouds"]
        bake.update(flag)
        path.write_text(json.dumps(bake))
        light_path = out / build.LIGHT_FILE
        light_path.write_text(
            json.dumps(json.loads(light_path.read_text()) | {"bake": bake})
        )
        with pytest.raises(build.StaleModel, match="bake light encode"):
            self.steps(out, glow, "encoded")
        assert not list(out.glob("bits.*"))
        with pytest.raises(build.StaleModel, match="bake light encode"):
            self.steps(out, glow, "light")
        (out / build.ENCODING_FILE).write_text(json.dumps(flag))
        with pytest.raises(build.StaleModel, match="bake light encode"):
            build.read_encoding(out)

    def test_light_layout_rejects_numeric_false(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light")
        path = out / build.LIGHT_FILE
        record = json.loads(path.read_text())
        record["bake"]["separate_clouds"] = 0
        path.write_text(json.dumps(record))
        with pytest.raises(build.StaleModel, match="run light"):
            self.steps(out, glow, "encoded")
        assert not list(out.glob("bits.*"))

    def test_a_whole_run_reads_back_with_its_shapes_and_boxes(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light", "encoded")
        raw = build.read_encoding(out)
        assert raw["shapes"]["bits.inner.low.npy"] == [2, 2, 2]
        assert raw["boxes"]["inner"] == {
            "half_extent_pc": [1000.0, 1000.0, 300.0],
            "z_scale_pc": 50.0,
        }

    def test_the_light_is_the_model_whole_in_both_tiers(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light")
        for tier in build.TIERS:
            for box in build.BOXES:
                assert np.allclose(np.load(out / build.light_name(box, tier)), 3.0)

    def test_a_new_bake_refuses_the_old_light(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light", "encoded")
        (out / calibrate.CALIBRATION).write_text(json.dumps({"fit": 2}))
        self.steps(out, glow, "bake")
        with pytest.raises(build.StaleModel, match="another bake"):
            self.steps(out, glow, "encoded")

    def test_a_bake_on_another_calibration_is_not_encoded(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light")
        (out / calibrate.CALIBRATION).write_text(json.dumps({"fit": 2}))
        with pytest.raises(build.StaleModel, match="calibration"):
            self.steps(out, glow, "encoded")

    def test_the_read_refuses_a_calibration_changed_since(self, run):
        out, glow = run
        self.steps(out, glow, "bake", "light", "encoded")
        (out / calibrate.CALIBRATION).write_text(json.dumps({"fit": 2}))
        with pytest.raises(build.StaleModel, match="calibration"):
            build.read_encoding(out)

    def test_the_light_refuses_a_bake_not_of_its_record(self, run):
        out, glow = run
        self.steps(out, glow, "bake")
        np.save(out / build.bake_name("inner"), np.zeros((4, 4, 4, 3), np.float32))
        with pytest.raises(build.StaleModel, match="bake"):
            self.steps(out, glow, "light")
