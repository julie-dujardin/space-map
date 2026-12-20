import numpy as np

from space_map_data.launch_imagery import photo
from space_map_data.launch_imagery.grid import Box

BOX = Box(13, 0, 0, 512, 512)


class TestLeastCut:
    def test_runs_along_the_cheap_ring(self):
        rows, columns = np.mgrid[0:60, 0:60]
        away = np.hypot(rows - 30, columns - 30)
        cost = np.where(abs(away - 18) < 1.5, 0.01, 1.0)
        kept = photo._least_cut(cost, np.zeros(cost.shape), away < 6, away < 27)
        assert kept[away < 16].all()
        assert not kept[away > 20].any()

    def test_stays_inside_the_ground_allowed(self):
        must, may = np.zeros((40, 40), bool), np.zeros((40, 40), bool)
        must[18:22, 18:22], may[10:30, 10:30] = True, True
        # Paid well to keep land, and still no further than it may.
        kept = photo._least_cut(np.ones((40, 40)), np.full((40, 40), 50.0), must, may)
        assert (kept == may).all()


class TestMatch:
    def test_takes_the_tone_of_the_ground_and_keeps_the_detail(self):
        rng = np.random.default_rng(1)
        texture = rng.normal(0, 8, (512, 512, 1)).astype(np.float32)
        picture = np.array([90, 110, 70], np.float32) + texture
        ground = np.full((512, 512, 3), (60, 70, 65), np.float32)
        seen = np.ones((512, 512), bool)
        out = photo.match(picture, seen, ground, np.ones((512, 512), np.float32), BOX)
        assert np.abs(out.mean((0, 1)) - (60, 70, 65)).max() < 2
        assert out[..., 1].std() > 3

    def test_is_the_ground_where_there_is_no_photo(self):
        ground = np.full((512, 512, 3), 50, np.float32)
        out = photo.match(
            np.zeros_like(ground),
            np.zeros((512, 512), bool),
            ground,
            np.ones((512, 512), np.float32),
            BOX,
        )
        assert (out == ground).all()
