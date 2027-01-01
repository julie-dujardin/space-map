import json

import httpx
import numpy as np
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import frames
from space_map_data.launch_imagery.structures.config import Flight, Seams
from space_map_data.launch_imagery.structures.frames import Frames, Overhead
from tests.launch_imagery.flights import flight, strip, write_seams

# The Vehicle Assembly Building.
LON, LAT = np.array([-80.6509]), np.array([28.5861])
UNKNOWN = np.zeros(1)


@pytest.fixture
def read(tmp_path):
    def _read(*strips: dict, clock: str = "UTC", **settings) -> Frames:
        path = tmp_path / "seams.geojson"
        write_seams(path, *strips)
        return Frames.read(path, flight(2025, clock, **settings))

    return _read


class TestFetch:
    BOX = Box.of_tiles(12, 2260, 1397, 2260, 1397)

    def _fetch(self, answer: dict) -> bytes:
        def host(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/Dates/FeatureServer/6/query")
            assert request.url.params["geometry"].startswith(str(self.BOX.bounds[0]))
            return httpx.Response(200, json=answer)

        with httpx.Client(transport=httpx.MockTransport(host)) as client:
            return frames.fetch(client, Seams("Dates", "UTC", layer=6), self.BOX)

    def test_keeps_what_the_host_sends(self):
        answer = {"features": [strip(-80, 28, 0)]}
        assert json.loads(self._fetch(answer)) == answer

    @pytest.mark.parametrize(
        "answer",
        [
            {"error": {"code": 400}},
            {"features": []},
            {"features": [{}], "properties": {"exceededTransferLimit": True}},
            {"features": [{}], "exceededTransferLimit": True},
        ],
    )
    def test_refuses_an_error_or_a_part(self, answer):
        with pytest.raises(DownloadError, match="Dates"):
            self._fetch(answer)


class TestLean:
    def test_grows_from_the_middle_of_the_strip(self, read):
        found = read(strip(LON[0], LAT[0], 0.4))
        assert found.lean(LON, LAT) == pytest.approx(np.array([[0.4, 0]]), abs=1e-3)
        middle = LON - 0.4 * 5 / 111.32 / np.cos(np.radians(LAT))
        assert found.lean(middle, LAT) == pytest.approx(np.zeros((1, 2)), abs=1e-3)

    def test_is_that_of_the_strip_on_the_place_or_beside_it(self, read):
        found = read(
            strip(-80.7, LAT[0], 0, half_deg=(0.04, 0.1)),
            strip(-80.6, LAT[0], 0, "06/21/2025 17:40", half_deg=(0.04, 0.1)),
        )
        lon = np.array([-80.67, -80.63, -80.655])
        assert found.number(lon, LAT.repeat(3)).tolist() == [0, 1, 0]
        east = found.lean(lon, LAT.repeat(3))[:, 0]
        assert east[0] > 0.5 and east[1] < -0.5 and east[2] > 0.5

    def test_has_the_offset_of_the_flight(self, read):
        found = read(strip(LON[0], LAT[0], 0.4), off_km=0.5)
        assert found.lean(LON, LAT)[0, 0] == pytest.approx(0.3, abs=1e-3)

    @pytest.mark.parametrize(("exposures", "north"), [(True, -0.02), (False, 0)])
    def test_goes_north_and_south_in_an_exposure_alone(self, read, exposures, north):
        found = read(strip(LON[0], LAT[0], 0.4), exposures=exposures)
        south_of_middle = LAT - 0.1 / 111.32
        lean = found.lean(LON, south_of_middle)
        assert lean == pytest.approx(np.array([[0.4, north]]), abs=1e-3)

    @pytest.mark.parametrize("east_west", [True, False])
    def test_an_aslant_exposure_has_one_middle(self, read, east_west):
        """Its strip goes to the south east: at each latitude its middle is
        elsewhere."""
        row = strip(LON[0], LAT[0], 0)
        west = LON[0] - 0.05
        row["geometry"]["coordinates"] = [
            [
                (west, LAT[0] - 0.1),
                (west + 0.02, LAT[0] - 0.1),
                (west + 0.1, LAT[0] + 0.1),
                (west + 0.08, LAT[0] + 0.1),
                (west, LAT[0] - 0.1),
            ]
        ]
        found = read(row, exposures=True, east_west=east_west)
        lon, lat = LON + 0.01, LAT + 0.025
        km = 0.01 * 111.32 * np.cos(np.radians(LAT[0]))
        lean = found.lean(lon, lat)
        assert lean[0, 0] == pytest.approx(km / 5 if east_west else 0, abs=0.01)
        assert lean[0, 1] == pytest.approx(0.025 * 111.32 / 5, abs=0.01)


class TestShadow:
    def test_is_that_of_the_almanac(self, read):
        # Azimuth and elevation of the sun: 90.0 and 38.3 degrees.
        found = read(
            strip(LON[0], LAT[0], 0, "07/30/2025 09:46"), clock="America/New_York"
        )
        shadow = found.shadow(LON, LAT, UNKNOWN)
        assert shadow == pytest.approx(np.array([[-1.27, -0.02]]), abs=0.02)

    def test_a_strip_has_its_first_time_at_the_end_it_starts_from(self, read):
        """From before noon to after it, over the north of the strip."""
        found = read(
            strip(LON[0], LAT[0], 0, "06/21/2025 15:24", "06/21/2025 19:24"),
        )
        north = LAT + 0.08
        east = {
            heading: found.shadow(LON, north, np.array([heading]))[0, 0]
            for heading in (-1, 0, 1)
        }
        assert east[-1] < -0.3 and east[1] > 0.3
        assert east[0] == pytest.approx(0, abs=0.02)

    @pytest.mark.parametrize("time", ["07/30/2025 09:46", "07/30/2025 02:00"])
    def test_refuses_a_clock_that_has_no_high_sun(self, read, time):
        with pytest.raises(ValueError, match="clock is not UTC"):
            read(strip(LON[0], LAT[0], 0, time))

    def test_one_strip_of_an_evening_is_no_wrong_clock(self, read):
        evening = strip(LON[0] + 0.2, LAT[0], 0, "06/21/2025 23:40")
        found = read(*(strip(LON[0] + east, LAT[0], 0) for east in (0, 0.1)), evening)
        assert np.hypot(*found.shadow(LON + 0.2, LAT, np.zeros(2))[0]) > 2.5


class TestOverhead:
    def test_tops_lie_on_their_feet_and_the_sun_is_that_of_the_time(self):
        # Paranal on a morning of summer, with the sun in the east.
        seen = Overhead(Flight(2026, day="2026-01-13T14:36", orbit=True))
        lon, lat = np.array([-70.404]), np.array([-24.627])
        assert (seen.lean(lon, lat) == 0).all()
        ((east, north),) = seen.shadow(lon, lat, np.zeros(1))
        assert east == pytest.approx(-0.6, abs=0.02)
        assert north == pytest.approx(0.01, abs=0.02)

    def test_a_scene_without_its_time_is_refused(self):
        with pytest.raises(ValueError, match="needs its time"):
            Flight(2026, day="2026-01-13", orbit=True)
