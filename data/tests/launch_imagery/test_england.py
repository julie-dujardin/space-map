import json

import httpx
import numpy as np
import pytest

from space_map_data.launch_imagery import sites, squares
from space_map_data.launch_imagery.grid import Box
from space_map_data.launch_imagery.structures import lidar

CHILBOLTON = Box.over(18, -1.4387, 51.1448, -1.4381, 51.1452)
GREENWICH = Box.over(18, -0.0015, 51.4776, -0.001, 51.478)


@pytest.mark.parametrize(
    ("tile", "corner"),
    [("SU3535", (435, 135)), ("TQ6010", (560, 110)), ("SW7020", (170, 20))],
)
def test_the_place_is_in_the_name_of_a_tile(tile, corner):
    assert squares._tile(tile) == corner


def test_the_lidar_is_that_of_its_year():
    survey = "https://environment.data.gov.uk/tiles/collections/survey"
    points = "national_lidar_programme_point_cloud"

    def answer(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["type"] == "Polygon"
        found = [
            {
                "product": {"id": product},
                "year": {"id": year},
                "tile": {"id": "SU3535"},
                "uri": f"{survey}/{product}/{year}/1/SU3535",
            }
            for product in (points, "lidar_composite_dtm")
            for year in ("2019", "2021")
        ]
        return httpx.Response(200, json={"results": found})

    nothing = np.array([], object)
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        listed = lidar.listing(client, "ea_lidar-2021", [CHILBOLTON], nothing)
    assert listed["nodes"] == ["2021_87_27"]
    assert lidar.nodes_over(listed, CHILBOLTON) == listed["nodes"]
    link = listed["links"]["2021_87_27"]
    assert link.startswith(f"{survey}/{points}/2021/1/SU3535#")


def test_the_photos_that_a_person_saved_say_their_square():
    (fine, coarse) = (squares.PHOTOS[name] for name in sites.EA)
    names = ["ea-rgbn_2014_439_138.tif", "ea-rgbn_2014_441_138.tif"]
    assert fine.over(names, CHILBOLTON) == names[:1]
    names = ["ea-rgb_2008_538_176.tif", "ea-rgb_2008_540_176.tif"]
    assert coarse.over(names, GREENWICH) == names[:1]
    assert sites._ea("ea-rgbn", 2014, ("Q1",), ()).has_infrared
    assert not sites._ea("ea-rgb", 2008, ("Q3",), ()).has_infrared
