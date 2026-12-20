import numpy as np
import pytest

from space_map_data.launch_imagery import sites
from space_map_data.launch_imagery.grid import Box, enlarged

LP = "\n".join(
    "\t".join(row)
    for row in (
        ["#Site", "Code", *"-" * 8, "Longitude", "Latitude", "Error"],
        ["CC", "LC1", *"-" * 8, "  -80.5400 ", " 28.4700 ", "0.0002 "],
        ["KSC", "LC39A", *"-" * 8, " -80.6000 ", " 28.6000 ", "0.0001 "],
        ["CC", "LC43", *"-" * 8, " -80.5000 ", " 28.5000 ", "0.5000 "],
        ["CC", "-", *"-" * 8, "-", "-", "-"],
        ["V", "SLC4", *"-" * 8, "-120.6000", " 34.6000 ", "0.0001 "],
    )
)


@pytest.fixture
def plan(tmp_path, monkeypatch) -> sites.Plan:
    (tmp_path / "gcat").mkdir()
    (tmp_path / "gcat" / "lp.tsv").write_text(LP)
    monkeypatch.setattr(sites, "SOURCES_POSITION_DIR", tmp_path)
    return sites.Plan(sites.ImagerySite("cape", "Cape", ("cape-canaveral",)))


class TestPlan:
    def test_shows_the_pads_of_its_ranges_that_are_well_placed(self, plan):
        assert plan.places == [(-80.6, 28.6), (-80.54, 28.47)]

    def test_the_wide_box_is_whole_tiles_past_every_pad(self, plan):
        west, south, east, north = plan.wide.bounds
        assert west < -80.855 and east > -80.28
        assert south < 28.24 and north > 28.82
        assert plan.wide.at(10).x0 % 1024 == 0

    def test_the_photo_joins_the_pads_and_stops_off_the_shore(self, plan):
        coarse = plan.wide.at(9)
        lon = coarse.bounds[0] + np.arange(coarse.shape[1]) * coarse.degrees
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


def test_a_window_past_the_edge_repeats_the_last_pixel():
    image = np.arange(64, dtype=np.float32).reshape(1, 64).repeat(64, 0)
    out = enlarged(image, Box(9, 0, 0, 64, 64), Box(11, 200, 0, 300, 40))
    assert out.shape == (40, 100)
    assert np.allclose(out[:, -10:], 63, atol=0.5)
    assert np.allclose(np.diff(out[0, 10:40]), 0.25, atol=0.02)


@pytest.mark.parametrize("place", [(16.0, 69.1), (-180.0, 0.0)])
def test_refuses_a_site_that_is_not_whole_on_the_map(plan, place):
    with pytest.raises(ValueError, match="whole on the map"):
        _ = sites.Plan(sites.ImagerySite("far", "Far", (), also=(place,))).wide


def test_refuses_pads_too_far_apart_for_one_site(plan):
    also = ((0.0, 10.0), (15.0, 10.0))
    with pytest.raises(ValueError, match="too wide"):
        _ = sites.Plan(sites.ImagerySite("wide", "Wide", (), also=also)).wide


def test_a_level_up_spans_the_gap_between_rows():
    assert sites.coarser({4: (0, 1), 5: (8, 9), 6: (8, 9)}) == {2: (0, 4), 3: (4, 4)}
