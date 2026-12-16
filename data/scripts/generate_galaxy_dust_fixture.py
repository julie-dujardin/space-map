"""Write the frontend's dust fixture from the data code's
`images.view_ratio`, `transmission` and `view_magnitude`, which the galaxy
card's shader and the sprite's view table match
([frontend/src/lib/scene/starfield/galaxy-card.test.ts],
[frontend/src/lib/scene/starfield/galaxy-shape.test.ts]). The fixture is
committed; regenerate it after a change of the dust layer.

    cd data && uv run python scripts/generate_galaxy_dust_fixture.py
"""

import itertools
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from space_map_data.extrasolar.galaxies import dust_maps, images

OUTPUT = (
    Path(__file__).resolve().parents[2]
    / "frontend/src/lib/scene/starfield/__fixtures__/dust-ratio.ts"
)
HEADER = """/**
 * `images.view_ratio` [face-on A_V, cos to the camera, cos to Earth, height
 * ratio, ratio], `images.transmission` [depth, height ratio, transmission]
 * and `images.view_magnitude` [slot, normal, camera, Earth (3 each), mag] on
 * the view tables `DUST_VIEWS` (`images.dust_view` of two cards, by ID) of
 * the data code, by `data/scripts/generate_galaxy_dust_fixture.py`. The
 * vectors are on axes turned from the sky's, as a client's are.
 */

"""
# A disc of 48 texels with a lane of dust, flat and warped.
SIDE, HALF = 48, 60.0
PA, TILT = 30.0, 60.0
WARP = [
    [0.0, PA, TILT],
    [20.0, PA, TILT],
    [60.0, PA + 15, TILT + 5],
    [100.0, PA + 15, TILT + 5],
]


def view_card(warped: bool) -> list[list[int]]:
    """The view table of a synthetic disc card."""
    x, y = np.meshgrid(*[(np.arange(SIDE) + 0.5 - SIDE / 2) * (2 * HALF / SIDE)] * 2)
    light = np.exp(-np.hypot(x, y) / 15.0)
    dust = 0.5 + 1.5 * np.exp(-0.5 * ((y - 10) / 6) ** 2) + 0.8 * (x > 20)
    meta = {
        "kind": "card",
        "zero_point": 22.5,
        "size": [SIDE, SIDE],
        "half_arcsec": [HALF, HALF],
        "position_angle": PA,
        "inclination": TILT,
        "dust": {"height_ratio": 0.5},
    } | ({"rings": WARP} if warped else {})
    rgb, meta = images.encode(
        images.Baked(light, np.full(light.shape, 0.5), meta, dust)
    )
    return images.dust_view(rgb, meta)


def main() -> None:
    m31, m33 = dust_maps.M31_HEIGHT_RATIO, dust_maps.M33_HEIGHT_RATIO
    rng = np.random.default_rng(7)
    cases = [(0.5, 1.0, 0.3, 0.5), (1.0, 0.2, 0.5, m31), (2.0, 0.9, 0.57, m33)]
    for zeta in (m31, m33, 0.5, 0.3, 1.0):
        for _ in range(8):
            av = float(rng.choice([0.0, 0.02, 0.3, 1.0, 1.874, 2.196, 4.0]))
            cosines = rng.choice([1e-3, 0.01, 0.05, 0.2, 0.31, 0.57, 0.9, 1.0], 2)
            cases.append((av, float(cosines[0]), float(cosines[1]), zeta))
    ratios = [(*case, float(images.view_ratio(*case))) for case in cases]
    depths = [
        (depth, zeta, float(images.transmission(depth, zeta)))
        for depth, zeta in itertools.product(
            [0.0, 0.1, 1.0, 5.0, 20.0, 50.0, 300.0], [m31, 0.5, m33]
        )
    ]
    # Slot 0 is the flat card's, slot 1 the warped one's: their IDs' order.
    tables = {"7": view_card(False), "12": view_card(True)}
    centre = images.sheet_normals(np.array(WARP), np.zeros(1), np.zeros(1))[:, 0]
    centre /= np.linalg.norm(centre)
    earth = np.array([0.0, 0.0, -1.0])
    turn = Rotation.from_euler("zyx", [40, -25, 70], degrees=True).as_matrix()
    views = []
    for (slot, table), near in itertools.product(enumerate(tables.values()), (1, -1)):
        # The other near side mirrors the sheet through the sky's plane.
        normal = centre * np.array([near, near, 1])
        cameras = [earth, -earth, normal, *rng.normal(size=(30, 3))]
        cameras = [c / np.linalg.norm(c) for c in cameras]
        for camera in cameras:
            mag = images.view_magnitude(table, normal, earth, camera)
            vectors = [turn @ v for v in (normal, camera, earth)]
            views.append((slot, *np.concatenate(vectors), mag))
    # Face-on, the frame takes its fallback axis.
    for camera in (
        earth,
        np.array([0.3, -0.5, 0.81]) / np.linalg.norm([0.3, -0.5, 0.81]),
    ):
        mag = images.view_magnitude(tables["7"], earth, earth, camera)
        views.append(
            (0, *np.concatenate([turn @ v for v in (earth, camera, earth)]), mag)
        )

    def rows(values: Sequence[tuple[float, ...]]) -> str:
        return ",\n".join(
            "\t[" + ", ".join(f"{v:.9g}" for v in row) + "]" for row in values
        )

    def table_rows(table: list[list[int]]) -> str:
        return "[" + ", ".join("[" + ", ".join(map(str, r)) + "]" for r in table) + "]"

    OUTPUT.write_text(
        HEADER
        + "export const DUST_RATIO: [number, number, number, number, number][] = [\n"
        + rows(ratios)
        + "\n];\n\nexport const DUST_TRANSMISSION: [number, number, number][] = [\n"
        + rows(depths)
        + "\n];\n\nexport const DUST_VIEWS: Record<string, number[][]> = {\n"
        + ",\n".join(f"\t{k}: {table_rows(t)}" for k, t in tables.items())
        + "\n};\n\nexport const DUST_VIEW: number[][] = [\n"
        + rows(views)
        + "\n];\n"
    )
    print(
        f"{len(ratios)} ratios, {len(depths)} transmissions, {len(views)} views"
        f" → {OUTPUT}"
    )


if __name__ == "__main__":
    main()
