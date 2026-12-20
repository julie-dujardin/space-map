"""The depth surfaces of the Magellanic Clouds, on synthetic OGLE stars."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from space_map_data.galaxy import surfaces
from space_map_data.galaxy.surfaces import Cloud, Plane, Stars

DISC = Cloud("lmc", (80.05, -69.30), 6.0, True, False)
CLUMP = Cloud("smc", (16.25, -72.42), 6.0, False, True)
PLANE = Plane(50.0, 25.0, 150.0)


def _sky(
    cloud: Cloud, xi: np.ndarray, eta: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """RA and Dec (deg) of direction cosines at the Cloud's centre."""
    ra0, dec0 = np.radians(cloud.centre)
    east = np.array([-np.sin(ra0), np.cos(ra0), 0.0])
    north = np.array(
        [-np.sin(dec0) * np.cos(ra0), -np.sin(dec0) * np.sin(ra0), np.cos(dec0)]
    )
    toward = np.array(
        [np.cos(dec0) * np.cos(ra0), np.cos(dec0) * np.sin(ra0), np.sin(dec0)]
    )
    zeta = np.sqrt(1 - xi**2 - eta**2)
    v = xi[:, None] * east + eta[:, None] * north + zeta[:, None] * toward
    return np.degrees(np.arctan2(v[:, 1], v[:, 0])) % 360, np.degrees(
        np.arcsin(v[:, 2])
    )


def _stars(
    cloud: Cloud,
    count: int,
    distance,
    thickness: float,
    error: float,
    radius: float = 4.0,
    seed: int = 0,
) -> Stars:
    """Stars evenly over a disc of `radius` (deg) on the sky, at
    `distance(xi, eta, zeta, rng)` with an intrinsic spread and an error."""
    rng = np.random.default_rng(seed)
    r = np.radians(radius) * np.sqrt(rng.random(count))
    angle = 2 * np.pi * rng.random(count)
    xi, eta = r * np.sin(angle), r * np.cos(angle)
    zeta = np.sqrt(1 - xi**2 - eta**2)
    true = distance(xi, eta, zeta, rng) + rng.normal(0, thickness, count)
    ra, dec = _sky(cloud, xi, eta)
    return Stars(ra, dec, true + rng.normal(0, error, count), np.full(count, error))


def _depth(surface: surfaces.Surface, xi_deg: float, eta_deg: float) -> surfaces.Depth:
    ra, dec = _sky(surface.cloud, np.radians([xi_deg]), np.radians([eta_deg]))
    return surface.depth(ra, dec)


class TestReadStars:
    """The OGLE tables: Cloud by the first column, sexagesimal RA and Dec,
    then the distance and its error."""

    CEPHEIDS = (
        "# Location  OCVS_Id   Puls_mode    P         I      V    WI,V-I\n"
        "LMC OGLE-LMC-CEP-0004       1O  2.2296385  15.123 15.690 14.244  "
        "04:35:20.16 -69:48:07.7  51.03 1.40  -5.69 0.43   1.06 0.85  50.70 1.50  102 19\n"
        "SMC OGLE-SMC-CEP-0001        F  1.0000000  15.000 15.500 14.000  "
        "00:20:00.00 -73:00:00.0  60.00 1.80  0.0 0.4 0.0 0.8 60.0 1.9  100 20\n"
        "MBR OGLE-SMC-CEP-4700        F  1.0000000  15.000 15.500 14.000  "
        "02:30:00.00 -74:00:00.0  55.00 1.80  0.0 0.4 0.0 0.8 55.0 1.9  100 20\n"
    )
    RR_LYRAE = (
        "LMC OGLE-LMC-RRLYR-00001  0.6347521  18.772 19.455 17.713  -1.63 0.12  "
        "04:27:45.45 -70:43:12.0   50.23 1.46  -4.83 0.38   0.44 0.85  49.99 1.54\n"
    )

    def test_cepheids_of_a_cloud(self, tmp_path: Path):
        path = tmp_path / "table3.dat"
        path.write_text(self.CEPHEIDS)
        stars = surfaces.read_stars(path, 7, "lmc")
        assert stars.ra == pytest.approx([15 * (4 + 35 / 60 + 20.16 / 3600)])
        assert stars.dec == pytest.approx([-(69 + 48 / 60 + 7.7 / 3600)])
        assert (stars.distance, stars.error) == ([51.03], [1.40])
        assert len(surfaces.read_stars(path, 7, "smc").ra) == 1

    def test_rr_lyrae_columns(self, tmp_path: Path):
        path = tmp_path / "table2.dat"
        path.write_text(self.RR_LYRAE)
        stars = surfaces.read_stars(path, 8, "lmc")
        assert stars.dec == pytest.approx([-(70 + 43 / 60 + 12 / 3600)])
        assert (stars.distance, stars.error) == ([50.23], [1.46])


class TestFitPlane:
    """The plane of Jacyszyn-Dobrzeniecka et al. 2016 comes back from stars
    with errors and a spread about it."""

    def test_angles_and_distance(self):
        stars = _stars(DISC, 4000, lambda x, y, z, _: PLANE.along(x, y, z), 0.5, 1.4)
        plane, keep = surfaces.fit_plane(
            *surfaces.cosines(DISC, stars.ra, stars.dec), stars.distance, stars.error
        )
        assert plane.distance == pytest.approx(50.0, abs=0.1)
        assert plane.inclination == pytest.approx(25.0, abs=1.0)
        assert plane.nodes == pytest.approx(150.0, abs=3.0)
        assert keep.mean() > 0.98

    def test_near_side_is_nearer(self):
        near = np.radians(PLANE.nodes - 90)
        offset = np.radians(3.0)
        xi, eta = (
            offset * np.sin(near) * np.array([1, -1]),
            offset * np.cos(near) * np.array([1, -1]),
        )
        d = PLANE.along(xi, eta, np.sqrt(1 - xi**2 - eta**2))
        assert d[0] < PLANE.distance < d[1]


@pytest.fixture(scope="module")
def warped():
    """A disc whose western part (ξ < −2°) lies 2 kpc farther than its plane,
    0.8 kpc thick, seen with 1.4 kpc errors."""

    def distance(xi, eta, zeta, _):
        return PLANE.along(xi, eta, zeta) + np.where(xi < np.radians(-2), 2.0, 0.0)

    return surfaces.fit(_stars(DISC, 12000, distance, 0.8, 1.4), DISC, "young", size=32)


class TestDisc:
    """A tilted Cloud: plane, warp and thickness."""

    def test_warp(self, warped):
        for xi, warp in ((-3.2, 2.0), (2.5, 0.0), (0.0, 0.0)):
            depth = _depth(warped, xi, 0.0)
            want = PLANE.along(*(np.radians([xi, 0.0])), np.cos(np.radians(xi))) + warp
            assert depth.distance[0] == pytest.approx([want, want], abs=0.5)

    def test_thickness_without_the_errors(self, warped):
        fitted = warped.reach <= surfaces.REACH
        assert np.median(warped.thickness[0][fitted]) == pytest.approx(0.8, abs=0.15)

    def test_one_component(self, warped):
        assert warped.share == pytest.approx(np.full(warped.share.shape, 0.5))
        assert warped.distance[0] == pytest.approx(warped.distance[1])

    def test_past_the_stars_a_fill(self, warped):
        depth = _depth(warped, 0.0, 5.8)
        assert depth.reach[0] > surfaces.REACH
        inside = warped.reach <= surfaces.REACH
        assert np.isfinite(warped.distance).all()
        assert warped.thickness[0][~inside].max() <= warped.thickness[0][inside].max()


class TestClump:
    """An untilted Cloud whose east holds a second component 10 kpc nearer."""

    @pytest.fixture(scope="class")
    def clump(self):
        def distance(xi, eta, zeta, rng):
            near = (xi > np.radians(1.0)) & (rng.random(len(xi)) < 0.4)
            return np.where(near, 52.0, 62.0)

        return surfaces.fit(
            _stars(CLUMP, 9000, distance, 1.5, 1.8), CLUMP, "old", size=32
        )

    def test_two_components_in_the_east(self, clump):
        depth = _depth(clump, 2.6, 0.0)
        assert depth.distance[0] == pytest.approx([52.0, 62.0], abs=1.5)
        assert depth.share[0, 0] == pytest.approx(0.4, abs=0.12)
        assert depth.thickness[0] == pytest.approx([1.5, 1.5], abs=0.8)

    def test_one_in_the_west(self, clump):
        depth = _depth(clump, -2.0, 0.0)
        assert depth.distance[0] == pytest.approx([62.0, 62.0], abs=0.6)
        assert depth.thickness[0, 0] == pytest.approx(1.5, abs=0.5)

    def test_untilted_background(self, clump):
        assert clump.plane.inclination == 0.0

    def test_fill_stays_at_the_median(self):
        # The background is one distance on every line of sight, not the plane
        # of the sky, so the fill does not recede with angle from the centre.
        wide = replace(CLUMP, half_width=11.0, mixture=False)
        stars = _stars(wide, 3000, lambda x, y, z, _: np.full(len(x), 62.0), 0.5, 0.5)
        surface = surfaces.fit(stars, wide, "old", size=32)
        for xi, eta in ((0.0, 10.0), (10.6, 10.6), (-10.6, -10.6)):
            depth = _depth(surface, xi, eta)
            assert depth.reach[0] > surfaces.REACH
            assert depth.distance[0] == pytest.approx([62.0, 62.0], abs=0.3)


def _flat(population: str, thickness: float, reach: float) -> surfaces.Surface:
    """A raw surface of the LMC's grid on PLANE: one component, fitted (cell
    radius `reach`) within 4° of the centre and a fill beyond."""
    cloud, size = surfaces.CLOUDS["lmc"], 64
    axis = surfaces._grid_axis(cloud, size)
    north, east = np.meshgrid(axis, axis, indexing="ij")
    along = PLANE.along(east, north, np.sqrt(1 - east**2 - north**2))
    inside = np.hypot(east, north) < np.radians(4.0)
    return surfaces.Surface(
        cloud,
        population,
        PLANE,
        np.full((size, size), 0.5),
        np.stack((along, along)),
        np.where(inside, thickness, 0.8)[None].repeat(2, 0),
        np.where(inside, reach, 3.0),
        np.zeros((size, size)),
        np.zeros((2, size, size), bool),
        1.0,
    )


def _toward(surface: surfaces.Surface, angle: float, offset: float) -> surfaces.Depth:
    """The depth `offset` deg from the centre at position angle `angle` (deg)."""
    a, r = np.radians(angle), np.radians(offset)
    return _depth(surface, np.degrees(r * np.sin(a)), np.degrees(r * np.cos(a)))


class TestAdopt:
    """The surface that stars are placed on: at the host's distance, floored,
    and in the LMC disc in the gas layer, bent by the outer warps past the
    fitted cells."""

    LMC = surfaces.HOSTS["lmc"]

    @pytest.fixture(scope="class")
    def disc(self):
        return surfaces.adopt(_flat("young", 0.3, 1.0))

    def test_host_distance(self, disc):
        at = surfaces.cosines(
            disc.cloud, np.array([self.LMC.ra]), np.array([self.LMC.dec])
        )
        assert disc.plane.along(*at)[0] == pytest.approx(49.59)
        depth = disc.depth(np.array([self.LMC.ra]), np.array([self.LMC.dec]))
        assert depth.distance[0] == pytest.approx([49.59, 49.59], abs=0.01)
        assert depth.warp[0] == 0.0
        assert disc.plane.distance == pytest.approx(50.0 * disc.scale)

    def test_scale_from_the_background(self, disc):
        # A dip at the centre is structure, kept: it does not move the scale.
        raw = _flat("young", 0.3, 1.0)
        dipped = surfaces.adopt(replace(raw, distance=raw.distance - 1.0))
        assert dipped.scale == pytest.approx(disc.scale)

    def test_shape_kept(self, disc):
        raw = _flat("young", 0.3, 1.0)
        inside = raw.reach <= surfaces.REACH
        assert disc.distance[0][inside] == pytest.approx(
            raw.distance[0][inside] * disc.scale
        )

    @pytest.fixture(scope="class")
    def spheroid(self):
        return surfaces.adopt(_flat("old", 0.3, 1.0))

    def test_thickness_scaled_and_floored(self, spheroid):
        centre, outside = _toward(spheroid, 0, 0), _toward(spheroid, 0, 6)
        assert centre.thickness[0] == pytest.approx([0.5, 0.5])
        assert centre.floored[0].all()
        assert outside.thickness[0] == pytest.approx([0.8 * spheroid.scale] * 2)
        assert not outside.floored[0].any()

    def test_interpolated_floor(self, spheroid):
        for offset in np.linspace(3.6, 4.4, 20):
            depth = _toward(spheroid, 0, offset)
            np.testing.assert_array_equal(
                depth.floored, depth.thickness == surfaces.FLOOR
            )

    def test_disc_in_the_gas_layer(self, disc):
        # Fitted or filled, the disc is LAYER thick along its normal.
        size = disc.share.shape[0]
        mu = surfaces._sights(disc.cloud, size) @ surfaces._normal(disc.plane)
        assert disc.thickness * mu == pytest.approx(
            np.full((2, size, size), surfaces.LAYER)
        )
        assert not disc.floored.any()
        for angle, offset in ((0, 0), (0, 6), (PLANE.nodes + 90, 14.0)):
            assert not _toward(disc, angle, offset).floored.any()

    def test_far_side_warp(self, disc):
        # Past `end` the distance is the plane's, bent by the amplitude along a
        # sight line within 45° of the plane's normal.
        cases = ((PLANE.nodes + 90, 14.0, 4.0), (PLANE.nodes - 90, 12.0, 1.2))
        for angle, offset, amplitude in cases:
            bent = _toward(disc, angle, offset)
            plain = _toward(_flat("young", 0.3, 1.0), angle, offset)
            assert bent.warp[0] == pytest.approx(1.0)
            change = bent.distance[0, 0] - plain.distance[0, 0] * disc.scale
            assert amplitude < change < amplitude / np.cos(np.radians(45))

    def test_bend_at_each_place_in_the_plane(self, disc):
        # As the papers measure it: the height of each point of the surface
        # over the plane, against its own place along the steepest gradient.
        size = disc.share.shape[0]
        axis = surfaces._grid_axis(disc.cloud, size)
        north, east = np.meshgrid(axis, axis, indexing="ij")
        sight = np.stack((east, north, np.sqrt(1 - east**2 - north**2)), -1)
        point = sight * disc.distance[0][..., None]
        corners = np.radians([[0.0, 0.0], [3.0, 0.0], [0.0, 3.0]])
        z = np.sqrt(1 - (corners**2).sum(1))
        on = np.c_[corners, z] * disc.plane.along(*corners.T, z)[:, None]
        normal = np.cross(on[1] - on[0], on[2] - on[0])
        normal *= np.sign(normal[2]) / np.linalg.norm(normal)
        nodes = np.radians(disc.plane.nodes)
        far = np.cross(normal, [np.sin(nodes), np.cos(nodes), 0.0])
        far *= np.sign(far[2]) / np.linalg.norm(far)
        ra, dec = surfaces.WARP_ORIGIN
        o = np.concatenate(
            surfaces.cosines(disc.cloud, np.array([ra]), np.array([dec]))
        )
        o *= disc.plane.along(*o)
        height = (point - on[0]) @ normal
        along = (point - o) @ far
        outside = np.hypot(east, north) > np.radians(6.0)
        assert height[outside] == pytest.approx(
            surfaces._height(along[outside]), abs=0.02
        )

    def test_no_warp_before_the_onset(self, disc):
        for angle in (PLANE.nodes + 90, PLANE.nodes - 90, PLANE.nodes):
            assert _toward(disc, angle, 4.5).warp[0] == pytest.approx(0.0, abs=1e-9)

    def test_fill_gives_way(self, disc):
        # The fill's offset from the plane stays before the onset and is gone
        # where the papers alone give the bend.
        raw = _flat("young", 0.3, 1.0)
        offset = replace(raw, distance=raw.distance + (raw.reach > 1.5) * 0.6)
        shifted = surfaces.adopt(offset)
        for angle, at, change in ((PLANE.nodes, 8.0, 0.6), (PLANE.nodes + 90, 14.0, 0)):
            assert _toward(shifted, angle, at).distance[0, 0] == pytest.approx(
                _toward(disc, angle, at).distance[0, 0] + change * disc.scale, abs=0.01
            )

    def test_fitted_cells_keep_their_fit(self):
        fitted = replace(_flat("young", 0.3, 1.0), reach=np.ones((64, 64)))
        assert not surfaces.adopt(fitted).warp.any()

    def test_old_population_unwarped(self):
        assert not surfaces.adopt(_flat("old", 1.0, 1.0)).warp.any()


class TestExtend:
    """The fill past the fitted nodes is harmonic: here a ramp between two
    fixed columns."""

    def test_ramp(self):
        grid = np.zeros((1, 5, 6))
        grid[0, :, -1] = 1.0
        known = np.zeros((5, 6), bool)
        known[:, [0, -1]] = True
        filled = surfaces._extend(grid, known)
        assert filled[0] == pytest.approx(np.tile(np.linspace(0, 1, 6), (5, 1)))


def _table(stars: Stars, cloud: str, before: int) -> str:
    """Rows in the layout of an OGLE 3D-structure table."""
    lines = []
    for ra, dec, d, e in zip(stars.ra, stars.dec, stars.distance, stars.error):
        h, m = divmod(ra / 15 * 60, 60)
        dd, dm = divmod(abs(dec) * 60, 60)
        sky = f"{int(h):02d}:{int(m):02d}:{(m % 1) * 60:05.2f} -{int(dd):02d}:{int(dm):02d}:{(dm % 1) * 60:04.1f}"
        lines.append(
            " ".join(
                [
                    cloud.upper(),
                    *["0"] * (before - 1),
                    sky,
                    f"{d:.2f} {e:.2f}",
                    "0 0 0 0 0 0",
                ]
            )
        )
    return "\n".join(lines) + "\n"


class TestBuild:
    """`build` fits every Cloud and population from the tables and `load`
    gives them back."""

    def test_round_trip(self, tmp_path: Path):
        root = tmp_path / "root"
        for population, (key, before) in surfaces.TABLES.items():
            text = ""
            for name, cloud in surfaces.CLOUDS.items():
                text += _table(
                    _stars(
                        cloud, 1500, lambda x, y, z, _: np.full(len(x), 55.0), 1.0, 1.5
                    ),
                    name,
                    before,
                )
            name = "table3.dat" if population == "young" else "table2.dat"
            (root / key).mkdir(parents=True)
            (root / key / name).write_text(text)
        path = tmp_path / "surfaces.npz"
        surfaces.build(path, root, size=16)
        loaded = surfaces.load(path)
        assert set(loaded) == {(c, p) for c in surfaces.CLOUDS for p in surfaces.TABLES}
        smc = loaded["smc", "old"]
        assert smc.cloud == surfaces.CLOUDS["smc"]
        host = surfaces.HOSTS["smc"]
        depth = smc.depth(np.array([host.ra]), np.array([host.dec]))
        assert depth.distance[0] == pytest.approx([62.44, 62.44], abs=0.6)
        assert smc.scale == pytest.approx(62.44 / 55.0, abs=0.02)
        assert smc.distance.dtype == np.float32
        assert (smc.thickness >= surfaces.FLOOR).all()
        assert loaded["lmc", "young"].thickness.max() < surfaces.FLOOR
        assert loaded["lmc", "young"].warp.max() == pytest.approx(1.0)
        assert not loaded["lmc", "old"].warp.any()


@pytest.mark.data
def test_lmc_cepheid_plane_matches_the_paper():
    """Jacyszyn-Dobrzeniecka et al. 2016: i = 24.2° ± 0.7°, PA 151.4° ± 1.7°."""
    key, column = surfaces.TABLES["young"]
    stars = surfaces.read_stars(surfaces.ROOT / key / "table3.dat", column, "lmc")
    cloud = surfaces.CLOUDS["lmc"]
    plane, _ = surfaces.fit_plane(
        *surfaces.cosines(cloud, stars.ra, stars.dec), stars.distance, stars.error
    )
    assert len(stars.ra) == 4222
    assert plane.inclination == pytest.approx(24.2, abs=0.7)
    assert plane.nodes == pytest.approx(151.4, abs=1.7)


@pytest.mark.data
def test_product_follows_the_decisions():
    """The written product: each background at its host's distance, the LMC
    disc in the gas layer, no other thickness under the floor, the warps on
    the LMC disc only."""
    for (cloud, population), surface in surfaces.load().items():
        host = surfaces.HOSTS[cloud]
        at = surfaces.cosines(surface.cloud, np.array([host.ra]), np.array([host.dec]))
        assert surfaces.background(surface.cloud, surface.plane, *at)[0] == (
            pytest.approx(host.distance / 1000)
        )
        if (cloud, population) in surfaces.LAYERED:
            size = surface.reach.shape[0]
            normal = surfaces._normal(surface.plane)
            mu = surfaces._sights(surface.cloud, size) @ normal
            assert surface.thickness * mu == pytest.approx(
                np.full(surface.thickness.shape, surfaces.LAYER), rel=1e-6
            )
        else:
            assert surface.thickness.min() >= surfaces.FLOOR - 1e-6
        assert surface.warp.any() == ((cloud, population) in surfaces.WARPED)
