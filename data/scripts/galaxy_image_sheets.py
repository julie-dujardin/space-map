"""Contact sheets of baked galaxy cards, for a person to check the bake's flags.

Each tile is a card (asinh of its V light, tinted by its rest g − r) beside
the Legacy Surveys viewer's JPEG of the same field, the bake's flags under
them. Both are on the sky, north up and east left: the card is turned by its
position angle, and a `disc` card is foreshortened by its inclination, or
mapped through its rings where it has them. 48 tiles a page.

Run it from `data/`:

    uv run python scripts/galaxy_image_sheets.py --images <tiles>/v1/gximg \\
        --state <bake state dir> --out <dir> [--mode flagged|sample] \\
        [--count 96] [--token <bake token>]

The sheets show the last record of each galaxy baked with `--token`, by
default the token of the last bake recorded (`bake_state`). `flagged` takes
every galaxy whose record has flags; `sample` a random `--count` of them
all. The galaxies of the token with no baked record go to
`<out>/unbaked.txt`, a section per outcome (`bake_state.OUTCOMES`): only
`failed` ones are failures of the bake.
The viewer's JPEGs are kept under `<out>/viewer/`, by galaxy and field, so a
second run fetches only new ones. The defects that the person confirms go to
`constants/galaxies/image_defects.yaml` by hand.
"""

import argparse
import io
import logging
import random
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageDraw
from scipy import interpolate, ndimage

from space_map_data.download.common import load_config
from space_map_data.download.downloader import tls_context
from space_map_data.extrasolar.galaxies import bake_state, images

logger = logging.getLogger(__name__)

VIEWER = "https://www.legacysurvey.org/viewer/jpeg-cutout"
# The viewer's stretch saturates a bright galaxy to cyan at a coarse pixscale.
LAYER = "ls-dr11"
SIDE = 192
TEXT = 56
COLUMNS = 6
ROWS = 8
# The asinh stretch is linear under this share of the brightest texel.
SOFT = 0.02
# Rest g − r to tint (TINT_AT): blue, white, orange (TINT_RGB).
TINT_AT = (0.2, 0.6, 1.0)
TINT_RGB = ((0.55, 0.7, 1.0), (1.0, 1.0, 1.0), (1.0, 0.7, 0.4))


def render(data: bytes, meta: dict) -> Image.Image:
    """A card's light as asinh, tinted by its colour, on the sky over the
    field of `viewer`."""
    rgb = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(float)
    lo, hi = meta["light"]["log_range"]
    c0, c1 = meta["colour"]["range"]
    code = rgb[..., 0]
    texels = np.where(code > 0, 10 ** (lo + (code - 1) / 254 * (hi - lo)), 0.0)
    # Each pixel's offset from the centre (arcsec), north up and east left.
    step = 2 * max(meta["half_arcsec"]) / SIDE
    offsets = (SIDE / 2 - 0.5 - np.arange(SIDE)) * step
    east, north = np.meshgrid(offsets, offsets)
    nx, ny = meta["size"]
    if "rings" in meta:
        x, y, area = _through_rings(meta, east, north)
        # Light per sky area: a warped texel covers its own share of sky.
        texels = texels / area
    else:
        # The card's x is along the major axis, its y along the sky minor
        # axis, stretched by 1 / cos i in the disc frame (`images.bake`).
        pa = np.radians(meta["position_angle"])
        tilt = meta["inclination"] if meta["frame"] == "disc" else 0.0
        x = east * np.sin(pa) + north * np.cos(pa)
        y = (east * np.cos(pa) - north * np.sin(pa)) / np.cos(np.radians(tilt))
    at = [
        y / meta["texel_arcsec"] + ny / 2 - 0.5,
        x / meta["texel_arcsec"] + nx / 2 - 0.5,
    ]
    light = ndimage.map_coordinates(texels, at, order=1, cval=0.0)
    colour = ndimage.map_coordinates(
        c0 + rgb[..., 1] / 255 * (c1 - c0), at, order=1, mode="nearest"
    )
    soft = SOFT * light.max()
    level = np.arcsinh(light / soft) / np.arcsinh(light.max() / soft)
    tint = np.stack(
        [np.interp(colour, TINT_AT, [t[k] for t in TINT_RGB]) for k in range(3)], -1
    )
    return Image.fromarray(
        (np.clip(level[..., None] * tint, 0, 1) * 255).astype(np.uint8)
    )


def _through_rings(
    meta: dict, east: np.ndarray, north: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The disc point (x, y; arcsec) of each sky offset of a warped card, from
    the sky points of its texels (`images.ring_map`), far off the card where
    no texel lands; and the sky area of each texel, over a texel's."""
    nx, ny = meta["size"]
    texel = meta["texel_arcsec"]
    xs, ys = np.meshgrid(
        (np.arange(nx) + 0.5 - nx / 2) * texel, (np.arange(ny) + 0.5 - ny / 2) * texel
    )
    de, dn, _, area = images.ring_map(np.array(meta["rings"]), xs, ys)
    found = interpolate.griddata(
        (de.ravel(), dn.ravel()),
        np.stack([xs.ravel(), ys.ravel()], axis=-1),
        (east, north),
        fill_value=1e9,
    )
    return found[..., 0], found[..., 1], area


def viewer(client: httpx.Client, meta: dict, cache: Path) -> Image.Image:
    """The viewer's JPEG of the card's field, north up and east left,
    fetched once per field."""
    ra, dec = meta["centre"]
    size = 256
    pixscale = round(2 * max(meta["half_arcsec"]) / size, 4)
    path = cache / f"{meta['id']}-{LAYER}-{size}-{pixscale}.jpg"
    if not path.exists():
        response = client.get(
            VIEWER,
            params={
                "ra": ra,
                "dec": dec,
                "layer": LAYER,
                "pixscale": pixscale,
                "size": size,
            },
        )
        response.raise_for_status()
        # A later run trusts whatever the cache holds.
        try:
            Image.open(io.BytesIO(response.content)).verify()
        except (OSError, SyntaxError) as exc:
            raise ValueError(f"the viewer sent no image: {exc}") from exc
        cache.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(response.content)
        part.replace(path)
    return (
        Image.open(path).convert("RGB").resize((SIDE, SIDE), Image.Resampling.LANCZOS)
    )


def picks(
    state: bake_state.BakeState,
    mode: str,
    count: int,
    seed: int,
    token: str | None = None,
) -> tuple[list[int], dict[int, list[dict]], dict[int, dict]]:
    """The IDs of the cards to show (sorted), the flags of each from its
    last record of `token`, and the galaxies with no baked record."""
    baked, unbaked = state.latest(token)
    flags = {i: r["flags"] for i, r in baked.items()}
    if mode == "flagged":
        picked = [i for i in sorted(flags) if flags[i]]
    else:
        picked = sorted(
            random.Random(seed).sample(sorted(baked), min(count, len(baked)))
        )
    return picked, flags, unbaked


def unbaked_list(unbaked: dict[int, dict]) -> str:
    """The galaxies with no map, a section per outcome: name, ID and why."""
    lines = []
    for outcome in bake_state.OUTCOMES:
        found = [r for _, r in sorted(unbaked.items()) if r["outcome"] == outcome]
        lines.append(f"## {outcome}: {len(found)}")
        lines += [f"{r['name']} {r['id']} {r['error']}" for r in found]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("flagged", "sample"), default="flagged")
    parser.add_argument("--count", type=int, default=96)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--token")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    picked, flags, unbaked = picks(
        bake_state.BakeState(args.state), args.mode, args.count, args.seed, args.token
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "unbaked.txt").write_text(unbaked_list(unbaked))
    logger.info(
        "%d cards, %d pages; unbaked: %s",
        len(picked),
        -(-len(picked) // (COLUMNS * ROWS)),
        ", ".join(
            f"{sum(r['outcome'] == o for r in unbaked.values())} {o}"
            for o in bake_state.OUTCOMES
        ),
    )
    per_page = COLUMNS * ROWS
    with httpx.Client(
        headers={"User-Agent": load_config()["download"]["user_agent"]},
        follow_redirects=True,
        timeout=60.0,
        transport=httpx.HTTPTransport(verify=tls_context(), retries=3),
    ) as client:
        for page, start in enumerate(range(0, len(picked), per_page), 1):
            sheet = Image.new(
                "RGB", (COLUMNS * 2 * SIDE, ROWS * (SIDE + TEXT)), "black"
            )
            draw = ImageDraw.Draw(sheet)
            for k, id_ in enumerate(picked[start : start + per_page]):
                x, y = (k % COLUMNS) * 2 * SIDE, (k // COLUMNS) * (SIDE + TEXT)
                data = (args.images / images.CARD_PATH.format(id=id_)).read_bytes()
                meta = images.read_metadata(data)
                if meta is None:
                    raise ValueError(f"card {id_} has no metadata")
                sheet.paste(render(data, meta), (x, y))
                try:
                    sheet.paste(
                        viewer(client, meta, args.out / "viewer"), (x + SIDE, y)
                    )
                except (httpx.HTTPError, ValueError) as exc:
                    draw.text((x + SIDE + 4, y + 4), f"viewer: {exc}"[:40], fill="red")
                lines = [f"{meta['name']} {id_} {meta['frame']}"]
                lines += [f"{f['kind']} {f['value']:.2f}" for f in flags.get(id_, [])][
                    :3
                ]
                draw.text((x + 4, y + SIDE + 2), "\n".join(lines), fill="white")
            path = args.out / f"{args.mode}-{page:03d}.png"
            sheet.save(path)
            logger.info("wrote %s", path)


if __name__ == "__main__":
    main()
