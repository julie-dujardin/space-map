import numpy as np
import pyarrow as pa

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies.batches import by_region
from tests.extrasolar.conftest import centre


def regions_of(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    return sky.region_of(sky.cells(ra, dec))


class TestByRegion:
    """Batches hold whole regions up to a row budget; bad positions come last."""

    def batches(self, ra, dec, max_rows):
        def take(rows: np.ndarray) -> pa.Table:
            return pa.table({"row": rows})

        return [b["row"].to_numpy() for b in by_region(ra, dec, take, max_rows)]

    def test_every_row_once_by_region(self):
        places = [centre(cell) for cell in (5_000_000, 3_000_000, 5_000_001, 9_000_000)]
        ra = np.array([p[0] for p in places] * 3)
        dec = np.array([p[1] for p in places] * 3)
        found = self.batches(ra, dec, max_rows=6)
        assert sorted(np.concatenate(found).tolist()) == list(range(12))
        for rows in found:
            assert (np.diff(rows) > 0).all()
        # A batch never splits a region that it can hold.
        regions = regions_of(ra, dec)
        for region in np.unique(regions):
            holding = [
                i for i, rows in enumerate(found) if (regions[rows] == region).any()
            ]
            assert len(holding) == 1
        assert max(rows.size for rows in found) <= 6

    def test_a_large_region_is_split(self):
        ra, dec = np.full(5, centre(5_000_000)[0]), np.full(5, centre(5_000_000)[1])
        found = self.batches(ra, dec, max_rows=2)
        assert [rows.tolist() for rows in found] == [[0, 1], [2, 3], [4]]

    def test_invalid_positions_come_last(self):
        ra = np.array([np.nan, 10.0, 20.0])
        dec = np.array([0.0, 95.0, 5.0])
        found = self.batches(ra, dec, max_rows=10)
        assert [rows.tolist() for rows in found] == [[2], [0, 1]]
