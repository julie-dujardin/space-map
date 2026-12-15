"""The near sides of Iye et al. 2019 as a galaxy source."""

from pathlib import Path

import pytest

from space_map_data.extrasolar.galaxies.sources import iye
from tests.extrasolar.test_galaxy_kinematics import idents
from tests.extrasolar.test_galaxy_salo import vizier


def write_iye(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    seen = ["recno", "ID", "S/Z", "Dark", "Appr", "_RA", "_DE"]
    vizier(
        directory / "figure8.tsv",
        seen,
        [
            ["1", "NGC3031  ", "Z", "SW", "NW", "148.88821", "+69.06529"],
            ["2", "NGC772   ", "S", "? ", "NW", "029.83148", "+19.00763"],
        ],
    )
    for name in ("figure10.tsv", "figure11.tsv"):
        vizier(directory / name, seen, [])
    vizier(
        directory / "figure9.tsv",
        ["recno", "ID", "n_ID", "S/Z", "Dark", "Appr", "_RA", "_DE"],
        [["1", "NGC3521 ", " ", "S", "e ", "N", "166.45242", "-00.03589"]],
    )
    return directory


class TestNearSides:
    def test_seen_inferred_and_uncertain(self, tmp_path):
        rows = iye.near_sides(write_iye(tmp_path))
        assert [(r.name, r.near_side, r.near_side_inferred) for r in rows] == [
            ("NGC3031", 225.0, False),
            ("NGC3521", 90.0, True),
        ]

    def test_a_row_claims_its_galaxy(self, tmp_path):
        write_iye(tmp_path / "iye-2019")
        (table,) = iye.iye(iye.Places(), tmp_path).batches(idents())
        assert table["catalogue_id"].to_pylist() == ["NGC3031", "NGC3521"]
        assert table["near_side"].to_pylist() == pytest.approx([225.0, 90.0])
        assert table["near_side_inferred"].to_pylist() == [False, True]
