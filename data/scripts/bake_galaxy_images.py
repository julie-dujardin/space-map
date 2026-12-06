"""Bake the level-2 images of the galaxies of a manifest (`extrasolar/galaxies/images.py`).

The manifest is a JSON list. Each entry names a galaxy's node ID (`id`), its
centre (`ra`, `dec`) and redshift `z` as its row holds them, its `shape` row
(`structure.COLUMNS`: `normal_u`, `normal_v`, `thickness`, `bulge`, `type`,
`flags`, as the export writes them) and where its geometry comes from
(`geometry_source`), whether a catalogue calls it near edge-on (`edge_on`),
the AB magnitude of one image unit in each band (`zero_points`), and the
survey of the pixels as the map credits it: `source` (its name), `credit`,
`license` and `credit_url` (the page of its terms). The bake takes the shape
row's position angle and inclination (`structure.sky_geometry`), so that the
map lies in the plane of the sprite. A row whose tilt is from the hash
(`structure.TILT_GUESSED`) has the bake measure it.

The pixels: `survey: legacy-dr11` mosaics the DR11 bricks over a square of
half-side `field_arcsec` (`legacy.mosaic`) and masks the stars of their
Tractor catalogues; the map takes the tier of the `legacy-dr11` catalogue
entry. Otherwise `distribution` is the tier of the pixels, `images` names
the g and r FITS, `ps1_sources` a Pan-STARRS1 mean-object table of the field
and `gaia_sources` a Gaia DR3 table of it, whose astrometry picks the stars;
`colour_terms` (a, b, c) take that survey's g − r x to SDSS's,
x + a + b x + c x².

`sga2020` is the galaxy's name (GALAXY) in SGA-2020, null where SGA-2020 has
no entry at its centre. That gives the radius where SGA-2020 measures r at
26 mag/arcsec² (SMA_SB26), which the map reaches at least. The other
SGA-2020 galaxies of the field are masked: all but those at the centre,
which are the galaxy itself (`images.atlas_field`).

Run it from `data/`:

    uv run python scripts/bake_galaxy_images.py --manifest <json> \\
        --sga <downloads>/sources/catalogues/galaxy-structure/sga-2020/SGA-2020.fits \\
        --legacy <downloads>/sources/catalogues/galaxy-structure/legacy-dr11 \\
        --mosaics <scratch> --out <tiles>/v1/x

It writes each galaxy's card and map under `--out` (`images.write_images`),
and names the galaxy's known survey defects (`images.defects`) in its line.
"""

import argparse
import json
import logging
from pathlib import Path

import numpy as np
from astropy.io import fits

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.extrasolar.galaxies import images, legacy

logger = logging.getLogger(__name__)


def _sga(path: Path) -> dict[str, np.ndarray]:
    columns = ("GALAXY", "RA", "DEC", "D26", "BA", "PA", "SMA_SB26")
    with fits.open(path, memmap=True) as hdus:
        data = hdus["ELLIPSE"].data
        return {c: np.asarray(data[c]) for c in columns}


def _bricks(root: Path, ra: float, dec: float, half: float) -> list[str]:
    """The bricks on disk whose primary area meets the field's square."""
    with fits.open(root / legacy.BRICKS, memmap=True) as hdus:
        table = hdus[1].data
        names = np.char.strip(np.asarray(table["BRICKNAME"]).astype(str))
        ra1, ra2, dec1, dec2 = (
            np.asarray(table[c]) for c in ("RA1", "RA2", "DEC1", "DEC2")
        )
    h = half / 3600
    span = h / np.cos(np.radians(min(abs(dec) + h, 89.0)))
    lo, hi = (ra1 - ra + 180) % 360 - 180, (ra2 - ra + 180) % 360 - 180
    hit = (dec2 > dec - h) & (dec1 < dec + h) & (hi > -span) & (lo < span)
    found = [b for b in names[hit] if (root / f"tractor-{b}.fits").exists()]
    missing = sorted(set(names[hit]) - set(found))
    if missing:
        logger.warning("no bricks on disk for %s", ", ".join(missing))
    return found


def _galaxy(
    entry: dict,
    sga: dict[str, np.ndarray],
    legacy_root: Path,
    mosaics: Path,
    tiers: dict[str, str],
) -> tuple[images.Galaxy, np.ndarray]:
    ra, dec, z = entry["ra"], entry["dec"], entry["z"]
    if entry.get("survey") == "legacy-dr11":
        half = entry["field_arcsec"]
        bricks = _bricks(legacy_root, ra, dec, half)
        paths = legacy.mosaic(
            legacy_root, bricks, ra, dec, half, mosaics / entry["name"]
        )
        stars = legacy.sources(legacy_root, bricks, ra, dec, half)
        maskbits = paths.pop("maskbits")
        tier = tiers["legacy-dr11"]
    else:
        paths = {band: Path(file) for band, file in entry["images"].items()}
        stars = np.concatenate(
            [
                images.ps1_sources(Path(entry["ps1_sources"])),
                images.gaia_sources(Path(entry["gaia_sources"])),
            ]
        )
        maskbits = None
        tier = entry["distribution"]
    field = images.native_pixel_arcsec(paths["r"]) * _side(paths["r"]) / np.sqrt(2)
    neighbours, r26 = images.atlas_field(
        sga, entry.get("sga2020"), entry["name"], ra, dec, field
    )
    thickness, geometry, spheroid = images.shape_geometry(
        entry["shape"], ra, dec, entry["geometry_source"]
    )
    galaxy = images.Galaxy(
        id=entry["id"],
        name=entry["name"],
        ra=ra,
        dec=dec,
        z=z,
        thickness=thickness,
        edge_on=entry.get("edge_on", False),
        images=paths,
        zero_points=entry["zero_points"],
        survey=images.Survey(
            entry["source"],
            entry["credit"],
            entry["license"],
            entry["credit_url"],
            tier,
        ),
        colour_terms=tuple(entry.get("colour_terms", (0.0, 0.0, 0.0))),
        maskbits=maskbits,
        neighbours=neighbours,
        geometry=geometry,
        spheroid=spheroid,
        r26_arcsec=r26,
    )
    return galaxy, stars


def _side(path: Path) -> int:
    with fits.open(path, memmap=True) as hdus:
        return max(images._image_hdu(hdus).shape)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--sga", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--mosaics", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--only", nargs="*", default=(), help="Names of the manifest to bake."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    catalogue = _sga(args.sga)
    tiers = {c.key: c.distribution for c in load_catalogues("galaxy-structure")}
    known = images.defects()
    for entry in json.loads(args.manifest.read_text()):
        if args.only and entry["name"] not in args.only:
            continue
        galaxy, stars = _galaxy(entry, catalogue, args.legacy, args.mosaics, tiers)
        written = images.write_images(
            images.bake(galaxy, stars, entry.get("token", "1")), args.out
        )
        sizes = ", ".join(
            f"{kind} {(args.out / path.format(id=galaxy.id)).stat().st_size / 1024:.0f} kB"
            for kind, path in (("card", images.CARD_PATH), ("map", images.MAP_PATH))
            if kind in written
        )
        flaws = ", ".join(d.kind for d in known.get(galaxy.name, ())) or "none"
        print(
            f"{galaxy.name}: {len(stars)} sources, {len(galaxy.neighbours)} neighbours,"
            f" {sizes}, known defects {flaws},"
            f" {json.dumps(written.get('map', written['card']))}",
            flush=True,
        )


if __name__ == "__main__":
    main()
