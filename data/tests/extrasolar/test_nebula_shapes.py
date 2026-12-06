"""Tests for the shape file, the Gaussian fit, the mesh readers and the split into regions."""

import json

import numpy as np
import pytest
from scipy.special import ndtr

from space_map_data.extrasolar.nebulae.shapes import build, check, fit, format, sources
from space_map_data.extrasolar.nebulae.shapes.fit import fit_gaussians, sample_surface


def _shape(n: int = 5, bands: int = 2) -> format.Shape:
    rng = np.random.default_rng(1)
    a = rng.normal(size=(n, 3, 3))
    return format.Shape(
        header={"key": "test", "reference_distance_pc": 1000.0, "lacks": ["[O III]"]},
        centres=rng.normal(size=(n, 3)),
        covariances=a @ a.transpose(0, 2, 1),
        shares=np.full((n, bands), 1.0 / n),
        bands=[
            {"id": f"b{k}", "lines": ["hbeta"], "total": None} for k in range(bands)
        ],
    )


def _sphere(subdivisions: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """A unit sphere as a subdivided octahedron."""
    vertices = [
        np.array(v, float)
        for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    ]
    faces = [
        (0, 2, 4),
        (2, 1, 4),
        (1, 3, 4),
        (3, 0, 4),
        (2, 0, 5),
        (1, 2, 5),
        (3, 1, 5),
        (0, 3, 5),
    ]
    middle: dict[tuple[int, int], int] = {}

    def mid(i: int, j: int) -> int:
        key = (min(i, j), max(i, j))
        if key not in middle:
            v = vertices[i] + vertices[j]
            vertices.append(v / np.linalg.norm(v))
            middle[key] = len(vertices) - 1
        return middle[key]

    for _ in range(subdivisions):
        new = []
        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            new += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        faces = new
    return np.array(vertices), np.array(faces)


class TestFormat:
    def test_a_shape_reads_back_as_written(self, tmp_path):
        shape = _shape()
        size = format.write(tmp_path / "s.nebs", shape)
        back = format.decode((tmp_path / "s.nebs").read_bytes())
        assert size == (tmp_path / "s.nebs").stat().st_size
        assert back.header == shape.header
        assert back.bands == shape.bands
        assert np.allclose(back.centres, shape.centres, rtol=1e-6)
        assert np.allclose(back.covariances, shape.covariances, rtol=1e-6)
        assert np.allclose(back.shares, shape.shares)

    def test_the_size_is_the_header_and_nine_floats_plus_one_per_band(self, tmp_path):
        size = format.write(tmp_path / "s.nebs", _shape(n=100, bands=1))
        header = size - 100 * 10 * 4
        assert 12 < header < 400
        assert header % 4 == 0

    def test_shares_must_have_one_column_per_band(self, tmp_path):
        shape = _shape()
        shape.shares = shape.shares[:, :1]
        with pytest.raises(ValueError, match="bands"):
            format.write(tmp_path / "s.nebs", shape)

    def test_another_file_is_refused(self, tmp_path):
        (tmp_path / "x.nebs").write_bytes(b"PNG\x00" + bytes(20))
        with pytest.raises(ValueError, match="shape file"):
            format.decode((tmp_path / "x.nebs").read_bytes())

    def test_a_short_file_is_refused(self, tmp_path):
        (tmp_path / "x.nebs").write_bytes(b"NEBS")
        with pytest.raises(ValueError, match="shape file"):
            format.decode((tmp_path / "x.nebs").read_bytes())

    def test_the_arrays_read_back_can_be_changed(self, tmp_path):
        format.write(tmp_path / "s.nebs", _shape())
        back = format.decode((tmp_path / "s.nebs").read_bytes())
        back.centres[:, :2] *= 2.0
        back.shares[:] = 0.0


class TestFit:
    def test_one_gaussian_is_the_weighted_mean_and_covariance_plus_a_cell(self):
        rng = np.random.default_rng(0)
        points = rng.normal(size=(20000, 3)) * (1.0, 2.0, 0.5) + (3.0, -1.0, 2.0)
        cell = np.array((0.3, 0.3, 0.6))
        centres, covs, shares = fit_gaussians(
            points, np.ones((len(points), 1)), cell, 1
        )
        assert np.allclose(centres[0], (3.0, -1.0, 2.0), atol=0.05)
        expected = np.diag(np.array((1.0, 4.0, 0.25)) + cell**2 / 12)
        assert np.allclose(covs[0], expected, atol=0.08)
        assert shares.tolist() == [[1.0]]

    def test_two_blobs_get_one_gaussian_each_with_their_light(self):
        rng = np.random.default_rng(0)
        left = rng.normal(size=(500, 3)) * 0.1 - (5, 0, 0)
        right = rng.normal(size=(500, 3)) * 0.1 + (5, 0, 0)
        weights = np.r_[np.full(500, 1.0), np.full(500, 3.0)][:, None]
        centres, _, shares = fit_gaussians(np.r_[left, right], weights, np.zeros(3), 2)
        order = np.argsort(centres[:, 0])
        assert np.allclose(centres[order, 0], (-5, 5), atol=0.05)
        assert np.allclose(shares[order, 0], (0.25, 0.75))

    def test_each_band_keeps_its_own_shares(self):
        rng = np.random.default_rng(0)
        left = rng.normal(size=(500, 3)) * 0.1 - (5, 0, 0)
        right = rng.normal(size=(500, 3)) * 0.1 + (5, 0, 0)
        # Band 0 is all on the left, band 1 three quarters on the right.
        weights = np.r_[np.tile((2.0, 1.0), (500, 1)), np.tile((0.0, 3.0), (500, 1))]
        centres, _, shares = fit_gaussians(np.r_[left, right], weights, np.zeros(3), 2)
        order = np.argsort(centres[:, 0])
        assert np.allclose(shares[order], ((1.0, 0.25), (0.0, 0.75)))

    def test_the_budget_is_kept_and_the_shares_sum_to_one(self):
        rng = np.random.default_rng(0)
        points = rng.random((5000, 3))
        weights = rng.random((5000, 2))
        weights[:100] = 0
        centres, covs, shares = fit_gaussians(points, weights, np.full(3, 0.01), 300)
        assert len(centres) == len(covs) == len(shares) == 300
        assert np.allclose(shares.sum(axis=0), 1.0)
        assert (np.linalg.eigvalsh(covs) > 0).all()

    def test_samples_without_light_are_refused(self):
        with pytest.raises(ValueError, match="light"):
            fit_gaussians(np.zeros((3, 3)), np.zeros((3, 1)), np.ones(3), 2)

    def test_a_band_without_light_gets_zero_shares(self):
        rng = np.random.default_rng(0)
        weights = np.c_[rng.random(1000), np.zeros(1000)]
        _, _, shares = fit_gaussians(rng.random((1000, 3)), weights, np.zeros(3), 10)
        assert np.allclose(shares.sum(axis=0), (1.0, 0.0))

    def test_a_smooth_fit_widens_across_the_faces_its_groups_fill(self):
        rng = np.random.default_rng(0)
        points = rng.random((40000, 3)) * (2.0, 1.0, 1.0)
        weights = np.ones((len(points), 1))
        _, plain, _ = fit_gaussians(points, weights, np.zeros(3), 2)
        _, smooth, _ = fit_gaussians(points, weights, np.zeros(3), 2, smooth=True)
        # One filled face each, along x: half of the extra variance.
        factor = 1 + (fit.FACE_WIDENING - 1) / 2
        assert np.allclose(smooth[:, 0, 0], plain[:, 0, 0] * factor, rtol=0.03)
        across = (np.diagonal(c, axis1=1, axis2=2)[:, 1:] for c in (smooth, plain))
        assert np.allclose(*across, rtol=0.01)

    def test_a_smooth_fit_leaves_faces_without_light_alone(self):
        rng = np.random.default_rng(0)
        points = np.r_[rng.random((500, 3)) - (5, 0, 0), rng.random((500, 3))]
        weights = np.ones((len(points), 1))
        _, plain, _ = fit_gaussians(points, weights, np.zeros(3), 2)
        _, smooth, _ = fit_gaussians(points, weights, np.zeros(3), 2, smooth=True)
        assert np.allclose(smooth, plain)

    def test_points_in_one_place_stay_one_gaussian(self):
        points = np.r_[np.zeros((3, 3)), np.ones((1, 3))]
        centres, _, _ = fit_gaussians(points, np.ones((4, 1)), np.full(3, 0.1), 10)
        assert len(centres) == 2

    def test_a_sphere_becomes_flat_gaussians_on_its_surface(self):
        vertices, triangles = _sphere()
        points, spacing = sample_surface(vertices, triangles, 50000)
        centres, covs, _ = fit_gaussians(
            points, np.ones((len(points), 1)), np.full(3, spacing), 200
        )
        radius = np.linalg.norm(centres, axis=1)
        assert np.all((radius > 0.9) & (radius <= 1.0))
        values = np.linalg.eigvalsh(covs)
        assert np.median(values[:, 0] / values[:, 2]) < 0.1


class TestSurface:
    def test_points_spread_evenly_by_area(self):
        # Two triangles: one of area 1, one of area 3.
        vertices = np.array(
            ((0, 0, 0), (1, 0, 0), (0, 2, 0), (10, 0, 0), (13, 0, 0), (10, 2, 0)), float
        )
        points, spacing = sample_surface(
            vertices, np.array(((0, 1, 2), (3, 4, 5))), 40000
        )
        assert (points[:, 0] >= 10).mean() == pytest.approx(0.75, abs=0.01)
        assert spacing == pytest.approx(np.sqrt(4 / 40000))
        small = points[points[:, 0] < 10]
        assert (small[:, 0] + small[:, 1] / 2 <= 1 + 1e-9).all()


class TestReaders:
    def test_the_rotation_turns_the_axis_to_its_inclination_and_position_angle(self):
        turn = sources._rotation(30.0, 60.0)
        assert np.linalg.det(turn) == pytest.approx(1.0)
        axis = turn @ (0, 0, 1)
        i, pa = np.radians(30.0), np.radians(60.0)
        assert np.allclose(
            axis, (np.sin(i) * np.sin(pa), np.sin(i) * np.cos(pa), -np.cos(i))
        )
        assert np.allclose(sources._rotation(0.0, 0.0) @ (0, 0, 1), (0, 0, -1))

    def test_a_vtk_triangle_strip_becomes_triangles(self):
        text = (
            "# vtk DataFile Version 3.0\nvtk output\nASCII\nDATASET POLYDATA\n"
            "POINTS 4 float\n0 0 0 1 0 0 0 1 0 1 1 0\nTRIANGLE_STRIPS 1 5\n4 0 1 2 3\n"
        )
        vertices, triangles = sources._vtk_mesh(text)
        assert vertices.shape == (4, 3)
        assert triangles.tolist() == [[0, 1, 2], [1, 2, 3]]

    def test_an_x3d_face_set_becomes_triangles(self):
        text = (
            '<Shape><IndexedFaceSet solid="false" coordIndex="0 1 2 -1 2 3 0 -1">'
            '<Coordinate point="0 0 0 1 0 0 1 1 0 0 1 0"/></IndexedFaceSet></Shape>'
        )
        vertices, triangles = sources._x3d_mesh(text)
        assert vertices[2].tolist() == [1, 1, 0]
        assert triangles.tolist() == [[0, 1, 2], [2, 3, 0]]

    def test_mesh_parts_are_labelled_apart(self):
        triangles = np.array(((0, 1, 2), (3, 4, 5), (5, 4, 6)))
        label = sources._components(7, triangles)
        assert label[0] == label[2] != label[3] == label[6]


class TestRebuilt:
    def test_a_revolved_sphere_holds_its_volume(self):
        points, weights = sources._revolve(
            lambda rho, z: (np.hypot(rho, z) <= 1.0).astype(float), (1.0, 1.0), 0.02
        )
        assert weights.sum() == pytest.approx(4 / 3 * np.pi, rel=5e-3)
        assert np.linalg.norm(points, axis=1).max() < 1.0 + 0.02
        # The samples spread evenly round the axis.
        assert np.abs(points[:, :2].mean(axis=0)).max() < 1e-3

    def test_a_rebuilt_shape_gives_each_band_the_models_light(self):
        bands = [{"id": b, "lines": [b], "total": None} for b in ("halpha", "nii")]
        geometry = sources._rebuilt(
            "t",
            np.eye(3),
            np.array((1.0, 2.0, 3.0)),
            0.0,
            0.0,
            1000.0,
            budget=1,
            names=["T"],
            png="000.0+00.0",
            header={"lacks": []},
            bands=bands,
        )
        assert geometry.weights.tolist() == [[1, 1], [2, 2], [3, 3]]
        assert geometry.smooth
        assert geometry.header["lacks"][-1].startswith("line ratios")

    def test_lobes_follow_the_solf_ulrich_surface(self):
        lobe = sources._Lobes(1000, 100, 10, 2.0, (0, 60), 0.4, 10.0, 0.5)
        curve = lobe.curve()
        # 1 km/s for 1000 yr per kpc is 0.211 arcsec (Santander-Garcia 2008, Sect. 4.2).
        assert np.hypot(*curve[0]) == pytest.approx(10 * 0.211, rel=1e-3)
        end = np.radians(60)
        expected = 0.211 * (10 + 90 * np.sin(end) ** 2)
        assert np.hypot(*curve[3999]) == pytest.approx(expected, rel=1e-3)
        assert np.allclose(curve[4000:], curve[:4000] * (1, -1))

    def test_a_lobe_wall_has_its_thickness_and_latitudes(self):
        # Equal speeds make a sphere, where the normal is radial.
        lobe = sources._Lobes(1000, 10, 10, 2.0, (20, 60), 0.4, 10.0, 0.5)
        r = 10 * sources.AU_PER_KM_S_YEAR
        radial = np.array((r - 0.15, r + 0.15, r + 0.3, r, r))
        lat = np.radians((40, 40, 40, 10, 70))
        light = lobe.light(radial * np.cos(lat), radial * np.sin(lat))
        assert light.tolist() == pytest.approx([50.0, 50.0, 0.0, 0.0, 0.0])


class TestWorks:
    def test_a_work_takes_its_link_from_its_citation(self):
        davidson = "Davidson 1987, AJ 94, 964 (Table III), ADS 1987AJ.....94..964D"
        assert sources.work(davidson) == {
            "short": "Davidson 1987",
            "citation": davidson,
            "url": "https://ui.adsabs.harvard.edu/abs/1987AJ.....94..964D",
        }
        assert (
            sources.work(sources.SMITH_2006)["url"] == "https://doi.org/10.1086/503766"
        )
        assert sources.work("Lutz et al. 1989, A&A 1, 2")["url"] is None

    @pytest.mark.parametrize(
        ("code", "authors", "short"),
        [
            ("85..1535", "KOHOUTEK L., PAULS R. ", "Kohoutek & Pauls 1985"),
            (
                "IsWe87",
                "DE MUIZON M., PREITE  MARTINEZ A., HEYDARI-MALAYERI M.",
                "De Muizon et al. 1987",
            ),
            ("64.50001", "ALLER L.H., FAULKNER D.J", "Aller & Faulkner 1964"),
        ],
    )
    def test_an_acker_work_is_named_by_its_authors_and_year(self, code, authors, short):
        assert sources._acker_short(code, authors) == short


class TestBuild:
    def test_a_split_shape_lets_each_detail_file_replace_its_region(self):
        rng = np.random.default_rng(0)
        points = rng.normal(size=(20000, 3))
        # Band 1 is brighter to the east, so its region shares differ from band 0's.
        weights = rng.random((20000, 2)) * np.c_[np.ones(20000), 1 + (points[:, 0] > 0)]
        geometry = sources.Geometry(
            key="t",
            points=points,
            weights=weights,
            cell=np.full(3, 0.05),
            budget=80,
            header={"lighting": "emission"},
            bands=[
                {"id": band, "lines": [band], "total": {"flux_cgs": 2.0}}
                for band in ("hbeta", "halpha")
            ],
            identity={},
            regions=True,
        )
        files = dict(build._split(geometry))
        coarse = files["t.nebs"]
        assert np.allclose(coarse.shares.sum(axis=0), 1.0, atol=1e-6)
        region = build._octant(coarse.centres)
        for entry in coarse.header["regions"]:
            start, count = entry["coarse"]
            assert (region[start : start + count] == entry["region"]).all()
            detail = files[entry["file"]]
            assert detail.header["region"] == entry["region"]
            assert (build._octant(detail.centres) == entry["region"]).all()
            assert np.allclose(detail.shares.sum(axis=0), entry["share"], rtol=1e-5)
            inside = weights[build._octant(points) == entry["region"]].sum(
                axis=0
            ) / weights.sum(axis=0)
            run = coarse.shares[start : start + count].sum(axis=0)
            assert np.allclose(run, inside, atol=0.05)
            assert np.allclose(entry["share"], inside, atol=0.02)

    def test_the_detail_files_fill_the_faces_between_regions(self, monkeypatch):
        """No fit is cut at a region's faces, so the detail light per row of a blob
        holds across x = 0. Off-centre, so that no fit of the blob cuts there."""
        monkeypatch.setattr(build, "DETAIL_BUDGET", 2000)
        rng = np.random.default_rng(1)
        points = rng.normal((0.3, 0.2, 0.1), 0.5, size=(100_000, 3))
        cell = np.full(3, 0.01)
        geometry = sources.Geometry(
            key="t",
            points=points,
            weights=np.ones(len(points)),
            cell=cell,
            budget=50,
            header={"lighting": "emission"},
            bands=[{"id": "halpha", "lines": ["halpha"], "total": None}],
            identity={},
            regions=True,
        )
        details = [shape for _, shape in build._split(geometry)[1:]]
        centres = np.concatenate([d.centres for d in details])
        sigma = np.sqrt(np.concatenate([d.covariances for d in details])[:, 0, 0])
        light = np.concatenate([d.shares[:, 0] for d in details])
        edges = np.arange(-0.1, 0.1001, 0.02)
        cdf = ndtr((edges[None, :] - centres[:, :1]) / sigma[:, None])
        fitted = (light[:, None] * np.diff(cdf, axis=1)).sum(axis=0)
        samples = np.histogram(points[:, 0], edges)[0] / len(points)
        assert fitted / samples == pytest.approx(1.0, abs=0.1)

    def test_hash_rows_are_found_by_designation_then_by_name(self):
        rows = [(1169, "352.9+11.3", "K 2-16"), (840, "272.1+12.3", "NGC 3132")]
        by_png = build._identity({"png": "272.1+12.3", "names": ["x"]}, rows, set())
        by_name = build._identity(
            {"png": "352.9+11.4", "names": ["K2-16"]}, rows, set()
        )
        assert by_png["hash"]["id"] == 840
        assert by_name["hash"] == {"id": 1169, "png": "352.9+11.3", "name": "K 2-16"}

    def test_a_designation_hit_under_another_name_is_logged(self, caplog):
        rows = [(1169, "352.9+11.3", "K 2-16")]
        found = build._identity({"png": "352.9+11.3", "names": ["M 1-1"]}, rows, set())
        assert found["hash"]["id"] == 1169
        assert "under the name K 2-16" in caplog.text

    def test_a_missing_hash_row_is_logged(self, caplog):
        found = build._identity({"png": "000.0+00.0", "names": ["X 1"]}, [], set())
        assert found["hash"] is None
        assert "no HASH row" in caplog.text

    def test_a_new_build_removes_the_files_of_the_old_one(self, tmp_path):
        old = {"shapes": [{"key": "a", "files": ["a.nebs", "a.0.nebs"]}]}
        (tmp_path / "manifest.json").write_text(json.dumps(old))
        for name in ("a.nebs", "a.0.nebs", "a.png", "report.json", "keep.txt"):
            (tmp_path / name).write_text("")
        build._clear(tmp_path)
        assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]

    def test_a_directory_with_other_files_is_refused(self, tmp_path):
        (tmp_path / "notes.txt").write_text("")
        with pytest.raises(ValueError, match="manifest"):
            build._clear(tmp_path)

    def test_a_band_without_light_is_refused(self):
        with pytest.raises(ValueError, match="t: band sii has no light"):
            sources.Geometry(
                key="t",
                points=np.zeros((2, 3)),
                weights=np.array(((1.0, 0.0), (2.0, 0.0))),
                cell=np.ones(3),
                budget=1,
                header={},
                bands=[{"id": "halpha"}, {"id": "sii"}],
                identity={},
            )

    def test_one_dimensional_weights_are_one_band(self):
        geometry = sources.Geometry(
            key="t",
            points=np.zeros((3, 3)),
            weights=np.ones(3),
            cell=np.ones(3),
            budget=1,
            header={},
            bands=[{"id": "hbeta"}],
            identity={},
        )
        assert geometry.weights.shape == (3, 1)

    def test_a_green_name_must_be_in_the_catalogue(self):
        with pytest.raises(ValueError, match="Green"):
            build._identity({"green": "G999.9+00.0", "names": []}, [], {"G184.6-05.8"})

    def test_the_projected_image_holds_the_light(self):
        centres = np.array(((0.0, 0.0, 0.0), (0.3, -0.2, 0.5)))
        covs = np.stack([np.eye(3) * 0.01, np.diag((0.02, 0.005, 0.1))])
        image = check.gaussian_image(centres, covs, np.array((0.25, 0.75)), 1.0, (0, 1))
        assert image.sum() == pytest.approx(1.0, rel=1e-3)
        # Row 0 is north, so the second Gaussian, south-east, is in the lower right.
        row, col = np.unravel_index(image.argmax(), image.shape)
        assert row > check.PIXELS / 2 and col > check.PIXELS / 2

    def test_a_gaussian_narrower_than_a_pixel_keeps_its_light(self):
        # Pixels are 2 / PIXELS wide; this Gaussian sits between pixel centres.
        centres = np.array(((0.0, 0.0, 0.0),))
        covs = np.diag((1e-8, 1e-8, 1.0))[None]
        image = check.gaussian_image(centres, covs, np.array((1.0,)), 1.0, (0, 1))
        assert image.sum() == pytest.approx(1.0, rel=1e-3)
