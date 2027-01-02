from collections import Counter, defaultdict
from dataclasses import replace

import numpy as np
import pytest

from space_map_data.launch_imagery import sites
from space_map_data.launch_imagery.grid import Box, enlarged
from space_map_data.launch_imagery.structures import config

LP = """\
#Site Code Longitude Latitude Error
CC LC1 -80.54 28.47 0.0002
KSC LC39A -80.60 28.60 0.0001
CC LC43 -80.50 28.50 0.5
CC none - - -
V SLC4 -120.60 34.60 0.0001
AND U3 16.02 69.29 0.0001
KLC LP1 -152.34 60.0 0.0001
HMG Agate -3.05 30.77 0.0001
HMG Bechar -2.30 31.72 0.01
HMG Bacchus -3.06 30.84 0.0001
"""


@pytest.fixture
def found(tmp_path, monkeypatch) -> dict[str, sites.ImagerySite]:
    rows = []
    # A chain of pads in reach of one another, 3 degrees long.
    chain = "\n".join(
        f"YJ LP{i} {110 + i * 0.4:.1f} {21 + i * 0.1:.1f} 0.01" for i in range(8)
    )
    for line in (LP + chain).splitlines():
        site, code, *place = line.split()
        rows.append("\t".join([site, code, *"-" * 8, *(f" {v} " for v in place)]))
    (tmp_path / "gcat").mkdir()
    (tmp_path / "gcat" / "lp.tsv").write_text("\n".join(rows))
    monkeypatch.setattr(sites, "SOURCES_POSITION_DIR", tmp_path)
    return {site.slug: site for site in sites.imagery_sites()}


@pytest.fixture
def plan() -> sites.Plan:
    return sites.Plan(
        sites.ImagerySite("cape", "Cape", ((-80.6, 28.6), (-80.54, 28.47)))
    )


def test_a_photo_can_be_around_some_places_alone(plan):
    sea = np.zeros(plan.wide.at(9).shape, bool)
    near = replace(plan.site, shown=plan.site.places[:1])
    some, every = (one.footprint(sea)[0] for one in (sites.Plan(near), plan))
    alone = replace(plan.site, places=plan.site.places[:1], ground=plan.site.places)
    assert np.array_equal(some, sites.Plan(alone).footprint(sea)[0])
    assert some.sum() < every.sum()


class TestLaunchSites:
    def test_pads_that_share_tiles_are_one_site(self, found):
        # The pad that GCAT places badly is left out, the assembly building is in.
        assert found["cape-canaveral"].places == (
            (-80.6509, 28.5861),
            (-80.6, 28.6),
            (-80.54, 28.47),
        )
        assert found["cape-canaveral"].photo

    def test_a_range_spread_out_is_several_sites(self, found):
        assert len(found["hammaguir"].places) == 2
        assert found["hammaguir-bechar"].places == ((-2.3, 31.72),)
        assert found["hammaguir-bechar"].name.endswith("(Bechar)")

    def test_a_site_that_is_too_wide_is_left_out(self, found):
        assert set(found) - {site.slug for site in sites._WITHOUT_PAD} == {
            "andoya",
            "cape-canaveral",
            "hammaguir",
            "hammaguir-bechar",
            "kodiak",
            "vandenberg",
        }

    def test_a_test_site_goes_with_its_host(self, found):
        assert "masseys" not in found


class TestSitesWithoutPad:
    @pytest.fixture
    def found(self, tmp_path, monkeypatch) -> dict[str, sites.ImagerySite]:
        pads = [("LP1A", -97.1570, 25.9972), ("LX1", -97.1552, 25.9972)]
        rows = [
            "\t".join(["BCB", code, *"-" * 8, str(lon), str(lat), "0.0002"])
            for code, lon, lat in pads
        ]
        (tmp_path / "gcat").mkdir()
        (tmp_path / "gcat" / "lp.tsv").write_text("\n".join(rows))
        monkeypatch.setattr(sites, "SOURCES_POSITION_DIR", tmp_path)
        return {site.slug: site for site in sites.imagery_sites()}

    def test_has_the_ground_of_its_host_and_one_patch(self, found):
        host, guest = found["starbase"], found["masseys"]
        assert host.ids == ["starbase-10m", "starbase"]
        assert guest.ids == ["masseys"]
        assert sites.Plan(guest).wide == sites.Plan(host).wide

    def test_no_photos_beside_each_other_share_a_tile(self, found):
        def tiles(site: sites.ImagerySite) -> set[tuple[int, int]]:
            plan = sites.Plan(site)
            may, _ = plan.footprint(np.zeros(plan.wide.at(9).shape, bool))
            up = sites.BLOCK_LEVEL - sites.HOSTED_LEVEL
            return {(x >> up, y >> up) for x, y in plan.blocks(may).all}

        groups = defaultdict(list)
        for site in found.values():
            if site.photo:
                groups[site.host or site.slug].append(site)
        assert {"starbase", "siding-spring"} <= groups.keys()
        for group in groups.values():
            if len(group) > 1:
                count = Counter(tile for site in group for tile in tiles(site))
                assert max(count.values()) == 1, [site.slug for site in group]

    def test_one_without_a_host_has_its_own_ground(self, found):
        observatory = found["kitt-peak"]
        assert observatory.ids == ["kitt-peak-10m", "kitt-peak"]
        west, south, east, north = sites.Plan(observatory).wide.bounds
        for lon, lat in observatory.places:
            assert west < lon < east and south < lat < north

    def test_one_on_the_ground_of_another_is_left_out(self, found):
        near = sites.ImagerySite("near", "Near", ((-97.3, 26.1),))
        others = [found["masseys"], found["starbase"]]
        assert sites._shares(near, others) == "it shares tiles with starbase"
        assert not sites._shares(found["kitt-peak"], others)


class TestHosts:
    """Made-up observatories around one in the middle, whose 10 m patch ends 0.2
    degrees or more from it."""

    HOST = sites.ImagerySite("middle", "Middle", ((10.0, 45.0),))
    EAST = sites.Plan(HOST).wide.bounds[2]

    def _found(self, monkeypatch, *places: sites.ImagerySite) -> list:
        monkeypatch.setattr(sites, "_pads", list)
        monkeypatch.setattr(sites, "_WITHOUT_PAD", (self.HOST, *places))
        return sites.imagery_sites()[1:]

    def _guest(self, lon: float, lat: float = 45.0, slug="guest", host="middle"):
        return sites.ImagerySite(slug, "Guest", ((lon, lat),), host=host)

    def test_a_photo_on_the_patch_of_its_host_needs_no_other(self, monkeypatch):
        (guest,) = self._found(monkeypatch, self._guest(10.1))
        assert guest.ids == ["guest"]
        assert guest.first_level == sites.HOSTED_LEVEL
        assert sites.Plan(guest).wide == sites.Plan(self.HOST).wide

    def test_a_photo_past_it_has_a_patch_without_the_tiles_of_the_host(
        self, monkeypatch
    ):
        (guest,) = self._found(monkeypatch, self._guest(self.EAST + 0.12, 45.15))
        assert guest.ids == ["guest-10m", "guest"]
        assert guest.first_level == sites.PHOTO_LEVEL
        plan = sites.Plan(guest)
        assert plan.wide == sites.Plan(replace(guest, beside=())).wide
        x0, y0, x1, y1 = plan.wide.at(10).tiles()
        _, top, right, bottom = sites.Plan(self.HOST).wide.at(10).tiles()
        assert y0 < top <= y1 <= bottom
        assert x0 <= right < x1
        assert plan.rows == {
            row: (x0 if row < top else right + 1, x1) for row in range(y0, y1 + 1)
        }

    @pytest.mark.parametrize(
        ("place", "why"),
        [
            ((EAST, 45.0), "its photo is over the edge of the patch of middle"),
            ((20.0, 45.0), "it shares no tile with middle"),
        ],
    )
    def test_no_other_photo_can_have_that_host(self, monkeypatch, caplog, place, why):
        assert not self._found(monkeypatch, self._guest(*place))
        assert f"guest is left out: {why}" in caplog.text

    def test_one_beside_its_host_can_have_guests_too(self, monkeypatch):
        beside = self._guest(self.EAST + 0.12, slug="beside")
        found = self._found(
            monkeypatch,
            beside,
            self._guest(self.EAST + 0.2, slug="on", host="beside"),
            self._guest(10.1, slug="other"),
            self._guest(10.05, slug="last", host="other"),
        )
        assert [site.slug for site in found] == ["beside", "on", "other"]
        assert found[1].ground == beside.places

    def test_two_beside_one_host_share_no_tile(self, monkeypatch):
        near = [self._guest(self.EAST + 0.12, slug=slug) for slug in ("one", "two")]
        assert [site.slug for site in self._found(monkeypatch, *near)] == ["one"]


class TestPlan:
    def test_the_wide_box_is_whole_tiles_past_every_pad(self, plan):
        west, south, east, north = plan.wide.bounds
        assert west < -80.855 and east > -80.28
        assert south < 28.24 and north > 28.82
        assert plan.wide.at(10).x0 % 1024 == 0

    def test_the_photo_joins_the_pads_and_stops_off_the_shore(self, plan):
        coarse = plan.wide.at(9)
        lon = coarse.bounds[0] + np.arange(coarse.shape[1]) * coarse.step
        sea = np.broadcast_to(lon > -80.53, coarse.shape)
        may, must = plan.footprint(sea)
        assert (may | ~must).all()
        assert not may[:, lon > -80.515].any()
        assert must.any()

    def test_every_row_of_blocks_is_one_run_inside_the_box(self, plan):
        may, _ = plan.footprint(np.zeros(plan.wide.at(9).shape, bool))
        blocks = plan.blocks(may)
        x0, y0, x1, y1 = blocks.box.at(14).tiles()
        assert list(blocks.spans) == list(
            range(min(blocks.spans), max(blocks.spans) + 1)
        )
        assert all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in blocks.all)


@pytest.mark.parametrize("place", [(-180.0, 0.0), (180.0, 70.0), (16.0, -89.9)])
def test_refuses_a_site_at_the_edge_of_its_chart(place):
    assert sites._refused(sites._ground([place])) == "not in one piece on its chart"


@pytest.mark.parametrize(
    ("lat", "chart"), [(59.9, ""), (60.0, "north"), (-59.9, ""), (-60.0, "south")]
)
def test_a_site_is_on_a_cap_from_60_degrees(lat, chart):
    ground = sites._ground([(16.0, lat)])
    assert ground.chart == chart
    assert not sites._refused(ground)


def test_sites_on_two_charts_share_no_tiles():
    cap = sites.NorthCap.of_tiles(10, 5, 5, 6, 6)
    assert sites._apart(cap, Box.of_tiles(10, 5, 5, 6, 6))
    assert not sites._apart(cap, cap)


def test_a_window_past_the_edge_repeats_the_last_pixel():
    image = np.arange(64, dtype=np.float32).reshape(1, 64).repeat(64, 0)
    out = enlarged(image, Box(9, 0, 0, 64, 64), Box(11, 200, 0, 300, 40))
    assert out.shape == (40, 100)
    assert np.allclose(out[:, -10:], 63, atol=0.5)
    assert np.allclose(np.diff(out[0, 10:40]), 0.25, atol=0.02)


def test_a_level_up_spans_the_gap_between_rows():
    assert sites.coarser({4: (0, 1), 5: (8, 9), 6: (8, 9)}) == {2: (0, 4), 3: (4, 4)}


def test_no_ball_is_higher_over_its_roof_than_it_is_wide():
    balls = [
        ball
        for structures in vars(config).values()
        if isinstance(structures, config.Structures)
        for ball in structures.radomes
    ]
    assert balls
    for ball in balls:
        assert 0 < ball.top - ball.roof - ball.wall <= ball.across, ball.building
