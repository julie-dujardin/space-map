"""Bake the level-2 images of the galaxies of a manifest (`extrasolar/galaxies/images.py`).

The manifest is a JSON list (gzip if it ends in `.gz`), such as
`scripts/galaxy_image_set.py` writes from the export's rows. Each entry names a
galaxy's node ID (`id`), its PGC number (`pgc`, 0 for none), its centre
(`ra`, `dec`) and redshift `z` as its row holds them, its `shape` row
(`structure.COLUMNS`: `normal_u`, `normal_v`, `thickness`, `bulge`, `type`,
`flags`, as the export writes them) and where its geometry comes from
(`geometry_source`: `images.MEASURED` where the row took it from its map,
`structure.shape_rows`' "geometry of the image"), whether a catalogue calls
it near edge-on (`edge_on`), the AB magnitude of one image unit in each band
(`zero_points`), the survey of the pixels as the map credits it: `source`
(its name), `credit`, `license` and `credit_url` (the page of its terms),
and the bake's `token`, one for the whole manifest. The bake takes the shape
row's position angle and inclination (`structure.sky_geometry`), so that the
map lies in the plane of the sprite. A row whose tilt is from the hash
(`structure.TILT_GUESSED`), one that took it from its map and one with no
shape have the bake measure it (`images.shape_geometry`).

The pixels: `survey: legacy-dr11` mosaics the DR11 bricks over a square of
half-side `field_arcsec` (`legacy.mosaic`) and masks the stars of their
Tractor catalogues; the map takes the tier of the `legacy-dr11` catalogue
entry. The bricks are the entry's field (`bricks`, `missing` and `region`,
as `image_set.field` gives them), else those of the DR11 brick tables. A
brick that DR11 lacks is a `missing-brick` flag. A map that outgrows its
field (`images.FieldOutgrown`) is baked again in the field of its own R26
(`image_set.field_half`), at most FIELD_GROWTHS times and up to
`image_set.MAX_FIELD_ARCSEC`, from the brick tables. A map that outgrows a
fixed image (SDSS, FITS) fails. A field with a brick that DR11 covers and
that lacks a file on disk (`legacy.BRICK_FILES`) leaves the galaxy
NEEDS_BRICKS (`bake_state`): its bricks go to the state's NEEDED_BRICKS,
which the brick fetch reads, and a later run bakes it. `survey: sga-2020`
takes the group mosaic of SGA-2020, sky subtracted around the group: g and r
in `images`, `maskbits` and `tractor`, with the checks and tier of the DR11
route. It is a fixed image, whose edge may clip the sky region: SGA-2020 cut
some mosaics close about the group. A map that runs off it is baked from the
DR11 bricks of `field_arcsec` or of its own R26, whichever is larger. Otherwise
`distribution` is the tier of the pixels, and `gaia_sources` lists the Gaia
DR3 tables of the field, whose astrometry picks the stars. An entry with
`frames` mosaics the SDSS frames under it with the sky fitted again
(`sdss.mosaic`): `bin` native pixels to a mosaic pixel, and `body` the
galaxy's ellipse (semi-major axis in arcsec, axis ratio, position angle),
which the sky fit reads no sky in. Any other entry names the g and r FITS in
`images`, members of the tarball `archive` where it has one, which the bake
copies to the galaxy's scratch under `--mosaics`; a Pan-STARRS1 mean-object
table of the field in `ps1_sources` (null for an image whose stars are
Gaia's alone); and `colour_terms` (a, b, c) take that survey's g − r x to
SDSS's, x + a + b x + c x². The `neighbours` of an SDSS or FITS entry are
the other galaxies about it that the galaxy rows hold, as `images.Ellipse`
takes them (ra, dec, D26 in arcmin, axis ratio, position angle), out to
`image_set.NEIGHBOUR_REACH_ARCSEC`. Those on the image are masked over
`images.ROW_NEIGHBOUR_SHARE` of their R26; one at the centre is the galaxy
(`images.row_neighbours`). An image that reaches past
NEIGHBOUR_REACH_ARCSEC fails. A relative path in `frames`, `archive`,
`images` (with no `archive`), `maskbits`, `tractor`, `gaia_sources` or
`ps1_sources` is under
`--structure`, the galaxy-structure downloads, as `image_set.fixed_images`
names them. A galaxy that a table of tilted rings fits (`rings.TABLES`)
deprojects through them (`images.Rings`), and one with a dust map carries
it (`images.Dust`), both read from `--structure`. A dust map goes to the
galaxy that its source names, else to the manifest's galaxy nearest its
centre (`dust_maps.dust`).

`sga2020` is the galaxy's name (GALAXY) in SGA-2020, null where SGA-2020 has
no entry at its centre. That gives the radius where SGA-2020 measures r at
26 mag/arcsec² (SMA_SB26), which the map reaches at least, and the g and r
that the checks compare with. The other SGA-2020 galaxies of the field are
masked: all but those at the centre, which are the galaxy itself
(`images.atlas_field`). A galaxy with no ring brighter than 26 r
mag/arcsec² and no SMA_SB26 is NOT_DETECTED: it stays at level 1. So does
a MASKED one, whose map is mostly fill past its half-light radius
(`images.FILL_SHARE`): a star's or a neighbour's mask over a dense field
swallows the galaxy, and no card is written. Galaxies with known defects
(`images.defects`) are exempt.

Run it from `data/`:

    uv run python scripts/bake_galaxy_images.py --manifest <json> \\
        --sga <downloads>/sources/catalogues/galaxy-structure/sga-2020/SGA-2020.fits \\
        --legacy <downloads>/sources/catalogues/galaxy-structure/legacy-dr11 \\
        --mosaics <scratch> --out <scratch tiles>/v1/gximg --state <dir> --workers 4

Each galaxy is baked in one of `--workers` processes: the checks of
`image_checks` run on its mosaic, then its card and map go under `--out`
(`images.write_images`), and the mosaic is deleted unless `--keep-mosaics`.
`--state` records each galaxy (`bake_state`), with the known defects of
`images.defects`. A galaxy recorded as baked with the manifest's token, and
whose card is there, is skipped, so running again resumes; so is one
recorded NOT_DETECTED or MASKED. `--out` holds only the images of the baked: the
driver deletes the others when it starts, and a galaxy's images when it
ends unbaked. So bake into a tree of its own, never into the served one.
A baked galaxy's hero picture (`hero.py`) goes beside its card; once the
bake ends, each baked galaxy with none gets one from the images its map
was baked from.

A worker killed by the kernel (out of memory) breaks the pool. The
galaxies it held then run again one at a time, and one that kills its
worker alone fails; a new pool takes the rest.
"""

import argparse
import functools
import gzip
import json
import logging
import multiprocessing
import resource
import shutil
import tarfile
import time
import traceback
from collections import Counter
from collections.abc import Callable, Collection, Generator
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
from pathlib import Path

import numpy as np
from astropy.io import fits

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.extrasolar.galaxies import (
    bake_state,
    dust_maps,
    hero,
    image_checks,
    image_set,
    images,
    legacy,
    rings,
    sdss,
)
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

# Bakes a worker process runs before a fresh one takes over: numpy and
# astropy keep some memory between bakes.
TASKS_PER_WORKER = 20
KILLED = "BrokenProcessPool: its worker was killed, most likely out of memory"
# A map with no sky taken off grows its reach, so a second growth can be needed.
FIELD_GROWTHS = 2
_SGA_COLUMNS = ("GALAXY", "RA", "DEC", "D26", "BA", "PA", "SMA_SB26")
# Tables loaded once per process. A worker starts with the tables that the
# driver loaded (`_seed`), because a load takes seconds and a worker bakes only
# TASKS_PER_WORKER galaxies.
_sga: dict[str, np.ndarray] = {}
_sga_rows: dict[str, int] = {}
_bricks: dict[Path, image_set.Bricks] = {}


def _load_sga(path: Path) -> None:
    """SGA-2020's ELLIPSE columns."""
    if _sga:
        return
    with fits.open(path, memmap=True) as hdus:
        data = hdus["ELLIPSE"].data
        for c in (*_SGA_COLUMNS, "G_MAG_SB26", "R_MAG_SB26"):
            _sga[c] = np.asarray(data[c])
    names = np.char.strip(_sga["GALAXY"].astype(str))
    _sga_rows.update({name: k for k, name in enumerate(names)})


def _brick_tables(root: Path) -> image_set.Bricks:
    if root not in _bricks:
        _bricks[root] = image_set.Bricks(root)
    return _bricks[root]


def _seed(
    sga: dict[str, np.ndarray],
    sga_rows: dict[str, int],
    bricks: dict[Path, image_set.Bricks],
) -> None:
    _sga.update(sga)
    _sga_rows.update(sga_rows)
    _bricks.update(bricks)


class BricksAbsent(Exception):
    """Bricks of a field that DR11 covers and that are not on disk:
    `bricks`, [region, brick] each."""

    def __init__(self, bricks: list[list[str]]) -> None:
        super().__init__(f"bricks not on disk: {', '.join(b for _, b in bricks)}")
        self.bricks = bricks


def field(root: Path, entry: dict) -> dict:
    """The bricks of a legacy-dr11 entry's field (`image_set.field`). A
    brick that DR11 covers and that lacks a file under `root` raises
    BricksAbsent."""
    found = (
        entry
        if "bricks" in entry
        else image_set.field(
            _brick_tables(root), entry["ra"], entry["dec"], entry["field_arcsec"]
        )
    )
    if not found["bricks"]:
        raise ValueError(f"{entry['name']}: DR11 covers no brick of the field")
    absent = set(legacy.absent_bricks(root, [b for _, b in found["bricks"]]))
    if absent:
        raise BricksAbsent([[r, b] for r, b in found["bricks"] if b in absent])
    return found


@functools.cache
def _centres(manifest: Path) -> tuple[np.ndarray, np.ndarray]:
    """The ra and dec of the manifest's galaxies, once per process."""
    entries = _read_manifest(manifest)
    return np.array([e["ra"] for e in entries]), np.array([e["dec"] for e in entries])


def _structure(
    entry: dict, args: argparse.Namespace
) -> tuple[images.Rings | None, images.Dust | None]:
    """The rings and the dust map of an entry's galaxy, from `--structure`."""
    return rings.warp(entry["pgc"], args.structure), dust_maps.dust(
        entry["pgc"], entry["ra"], entry["dec"], _centres(args.manifest), args.structure
    )


def _rooted(entry: dict, root: Path) -> dict:
    """The entry with its relative file paths under `root`."""
    out = dict(entry)
    for key in ("frames", "archive", "ps1_sources", "maskbits", "tractor"):
        if out.get(key) is not None:
            out[key] = str(root / out[key])
    if "images" in out and "archive" not in out:
        out["images"] = {band: str(root / p) for band, p in out["images"].items()}
    if "gaia_sources" in out:
        out["gaia_sources"] = [str(root / p) for p in out["gaia_sources"]]
    return out


def _unpacked(archive: Path, members: dict[str, str], out: Path) -> dict[str, Path]:
    """The `members` of a tarball, by band, copied to `out` as `<band>.fits`."""
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    with tarfile.open(archive) as tar:
        for band, name in members.items():
            paths[band] = out / f"{band}.fits"
            part = paths[band].with_suffix(".part")
            source = tar.extractfile(name)
            if source is None:
                raise ValueError(f"{archive}: {name} is not a file")
            with source, part.open("wb") as f:
                shutil.copyfileobj(source, f)
            part.replace(paths[band])
    return paths


def _galaxy(
    entry: dict,
    legacy_root: Path,
    mosaics: Path,
    tier: str,
    given: tuple[images.Rings | None, images.Dust | None],
) -> tuple[images.Galaxy, np.ndarray, dict[str, Path] | None, dict | None]:
    ra, dec, z = entry["ra"], entry["dec"], entry["z"]
    mosaic = bricked = None
    if entry.get("survey") == "legacy-dr11":
        half = entry["field_arcsec"]
        bricked = field(legacy_root, entry)
        bricks = [b for _, b in bricked["bricks"]]
        paths = legacy.mosaic(
            legacy_root, bricks, ra, dec, half, mosaics / str(entry["id"])
        )
        mosaic = dict(paths)
        stars = legacy.sources(
            [legacy.brick_file(legacy_root, b, "tractor") for b in bricks],
            ra,
            dec,
            half,
        )
        maskbits = paths.pop("maskbits")
    elif entry.get("survey") == "sga-2020":
        # The group mosaic of SGA-2020, with its own sky: a fixed field.
        paths = {band: Path(file) for band, file in entry["images"].items()}
        maskbits = Path(entry["maskbits"])
        mosaic = paths | {"maskbits": maskbits}
        bricked = {"missing": [], "region": entry["region"]}
        half = images.native_pixel_arcsec(paths["r"]) * _side(paths["r"]) / 2
        stars = legacy.sources([Path(entry["tractor"])], ra, dec, half)
    else:
        if "frames" in entry:
            paths = sdss.mosaic(
                Path(entry["frames"]),
                ra,
                dec,
                entry["bin"],
                tuple(entry["body"]),
                mosaics / str(entry["id"]),
            )
            points = []
        else:
            paths = (
                _unpacked(
                    Path(entry["archive"]), entry["images"], mosaics / str(entry["id"])
                )
                if "archive" in entry
                else {band: Path(file) for band, file in entry["images"].items()}
            )
            # A fixed mosaic with no point-source table of its own gives null.
            named_points = entry["ps1_sources"]
            points = (
                [] if named_points is None else [images.ps1_sources(Path(named_points))]
            )
        stars = np.concatenate(
            [*points, *(images.gaia_sources(Path(p)) for p in entry["gaia_sources"])]
        )
        maskbits = None
        tier = entry["distribution"]
    extent = images.native_pixel_arcsec(paths["r"]) * _side(paths["r"]) / np.sqrt(2)
    if "neighbours" in entry and extent > image_set.NEIGHBOUR_REACH_ARCSEC:
        raise ValueError(
            f"{entry['name']}: the image reaches {extent:.0f}″, past the"
            " neighbours of its entry"
        )
    neighbours, r26 = images.atlas_field(
        {c: _sga[c] for c in _SGA_COLUMNS},
        entry.get("sga2020"),
        entry["name"],
        ra,
        dec,
        extent,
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
        neighbours=neighbours
        + images.row_neighbours(entry.get("neighbours", ()), ra, dec, extent),
        geometry=geometry,
        spheroid=spheroid,
        r26_arcsec=r26,
        field_grows=entry.get("survey") == "legacy-dr11",
        rings=given[0],
        dust=given[1],
    )
    return galaxy, stars, mosaic, bricked


def _side(path: Path) -> int:
    with fits.open(path, memmap=True) as hdus:
        return max(images._image_hdu(hdus).shape)


def _atlas(name: str | None) -> image_checks.Atlas | None:
    if name is None:
        return None
    k = _sga_rows[name]
    return image_checks.Atlas(
        float(_sga["G_MAG_SB26"][k]), float(_sga["R_MAG_SB26"][k])
    )


def _unbaked(entry: dict, outcome: str, error: str, **more) -> dict:
    return {
        "id": entry["id"],
        "name": entry["name"],
        "token": entry["token"],
        "outcome": outcome,
        "error": error,
        **more,
    }


def bake_one(entry: dict, args: argparse.Namespace, tier: str) -> dict:
    """Bake, check and write one galaxy: its record (`bake_state`), unbaked
    with its outcome when it raises."""
    started = time.time()
    growths = 0
    try:
        _load_sga(args.sga)
        # The rings and the dust do not change when the field grows.
        given = _structure(entry, args)
        while True:
            galaxy, stars, mosaic, bricked = _galaxy(
                _rooted(entry, args.structure), args.legacy, args.mosaics, tier, given
            )
            try:
                baked = images.bake(galaxy, stars, entry["token"])
                break
            except images.FieldOutgrown as outgrown:
                half = round(image_set.field_half(outgrown.r26_arcsec), 2)
                # An SGA-2020 group mosaic that the map runs off gives way
                # to the DR11 bricks of the entry's field, or of a grown one.
                sga = entry.get("survey") == "sga-2020"
                if sga:
                    half = max(half, entry["field_arcsec"])
                if (
                    (not galaxy.field_grows and not sga)
                    or growths == FIELD_GROWTHS
                    or (half <= entry["field_arcsec"] and not sga)
                    or half > image_set.MAX_FIELD_ARCSEC
                ):
                    raise
                entry = _grown(entry, half, args.legacy)
                growths += 1
        outer = baked.meta["outer_masked_share"]
        # A galaxy on the defect list keeps its card: its survey image, holes
        # and all, still beats the sprite.
        if outer > images.FILL_SHARE and entry["pgc"] not in images.defects():
            return _unbaked(
                entry,
                bake_state.MASKED,
                f"{outer:.0%} of the light past the half-light radius is fill",
            )
        flags = []
        if mosaic is not None and bricked is not None:
            checked = {
                "missing": bricked["missing"],
                "region": bricked["region"],
                "centre": (galaxy.ra, galaxy.dec),
                "r26_arcsec": galaxy.r26_arcsec
                or baked.meta["half_arcsec"][0] / images.MAP_EDGE,
            }
            flags = image_checks.check(
                mosaic, baked.meta, checked, _atlas(entry.get("sga2020")), galaxy.z
            )
        written = images.write_images(baked, args.out)
        hero.write(galaxy, max(baked.meta["half_arcsec"]), args.out)
        return {
            "name": galaxy.name,
            "id": galaxy.id,
            "token": entry["token"],
            "seconds": round(time.time() - started, 1),
            "worker_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "sources": len(stars),
            "neighbours": len(galaxy.neighbours),
            "field_growths": growths,
            "survey": entry.get("survey"),
            "field_arcsec": entry.get("field_arcsec"),
            "bytes": {
                kind: (args.out / path.format(id=galaxy.id)).stat().st_size
                for kind, path in (
                    ("card", images.CARD_PATH),
                    ("map", images.MAP_PATH),
                    ("hero", images.HERO_PATH),
                )
                if kind in written or kind == "hero"
            },
            "map": {
                k: baked.meta[k]
                for k in (
                    "size",
                    "texel_arcsec",
                    "frame",
                    "v_mag",
                    "rest_gr",
                    "masked_share",
                    "outer_masked_share",
                )
            },
            "flags": flags,
        }
    except images.NotDetected as exc:
        return _unbaked(entry, bake_state.NOT_DETECTED, str(exc))
    except BricksAbsent as exc:
        return _unbaked(
            entry,
            bake_state.NEEDS_BRICKS,
            str(exc),
            bricks=exc.bricks,
            field_arcsec=entry["field_arcsec"],
        )
    except Exception as exc:
        return _unbaked(
            entry,
            bake_state.FAILED,
            f"{type(exc).__name__}: {exc}",
            trace=traceback.format_exc(),
        )
    finally:
        if not args.keep_mosaics:
            shutil.rmtree(args.mosaics / str(entry["id"]), ignore_errors=True)


def _grown(entry: dict, half: float, legacy: Path) -> dict:
    """`entry` on the DR11 bricks of a field of half side `half` (arcsec)."""
    grown = image_set.field(_brick_tables(legacy), entry["ra"], entry["dec"], half)
    return entry | grown | image_set.SURVEY | {"field_arcsec": half}


def hero_one(entry: dict, args: argparse.Namespace, tier: str) -> dict:
    """Write the hero picture of a baked galaxy from the images its map was
    baked from (its entry's, or a grown field's as its `baked` record
    says), to the reach of its card: empty, or its error."""
    try:
        _load_sga(args.sga)
        record = entry.pop("baked")
        if record["field_growths"]:
            entry = _grown(entry, record["field_arcsec"], args.legacy)
        galaxy, _, _, _ = _galaxy(
            _rooted(entry, args.structure),
            args.legacy,
            args.mosaics,
            tier,
            (None, None),
        )
        # The map's reach, as `bake_one` gives it: a card's is padded.
        path = args.out / images.MAP_PATH.format(id=entry["id"])
        if not path.exists():
            path = args.out / images.CARD_PATH.format(id=entry["id"])
        meta = images.read_metadata(path.read_bytes())
        if meta is None:
            raise ValueError(f"{path.name} has no metadata")
        hero.write(galaxy, max(meta["half_arcsec"]), args.out)
        return {}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        if not args.keep_mosaics:
            shutil.rmtree(args.mosaics / str(entry["id"]), ignore_errors=True)


def _pooled(
    task: Callable[[dict], dict], queue: list[dict], workers: int
) -> Generator[tuple[dict, dict], None, list[dict]]:
    """`task` on the entries popped off `queue`, at most `workers` at once:
    each entry and its result as it ends. Returns the entries in flight when
    a worker died, none if it was idle; the others stay in `queue`."""
    tables = (_sga, _sga_rows, _bricks)
    pool = ProcessPoolExecutor(
        workers,
        mp_context=multiprocessing.get_context("forkserver"),
        max_tasks_per_child=TASKS_PER_WORKER,
        initializer=functools.partial(_seed, *tables) if any(tables) else None,
    )
    running: dict[Future, dict] = {}
    try:
        while queue or running:
            while queue and len(running) < workers:
                entry = queue.pop()
                try:
                    running[pool.submit(task, entry)] = entry
                except BrokenProcessPool:
                    queue.append(entry)
                    return list(running.values())
            ended, _ = wait(running, return_when=FIRST_COMPLETED)
            broken = []
            for future in ended:
                entry = running.pop(future)
                try:
                    result = future.result()
                except BrokenProcessPool:
                    broken.append(entry)
                    continue
                yield entry, result
            if broken:
                return broken + list(running.values())
        return []
    finally:
        pool.shutdown(cancel_futures=True)


def results(
    task: Callable[[dict], dict], entries: list[dict], workers: int
) -> Generator[tuple[dict, dict]]:
    """`task` over `entries` in `workers` processes: each entry and its
    result as it ends. A killed worker breaks the pool: the entries in
    flight then run again one at a time, and one that kills its worker
    alone gets a KILLED failure."""
    queue = entries[::-1]
    while queue:
        suspects = yield from _pooled(task, queue, workers)
        if suspects:
            logger.warning(
                "a worker died: %d galaxies run again one at a time", len(suspects)
            )
        for entry in suspects:
            # A pool that breaks before it takes the entry leaves it in `alone`.
            alone = [entry]
            while alone:
                if (yield from _pooled(task, alone, 1)):
                    yield entry, _unbaked(entry, bake_state.FAILED, KILLED, trace="")
                    break


def run(
    manifest: list[dict],
    task: Callable[[dict], dict],
    out: Path,
    state_dir: Path,
    workers: int,
    only: Collection[str] = (),
    hero_task: Callable[[dict], dict] | None = None,
) -> None:
    """Bake the galaxies of `manifest` (or its `only` names) that are not
    baked, NOT_DETECTED or MASKED with its token, record them in `state_dir` with
    the bricks that NEEDS_BRICKS galaxies wait for, and keep in the image
    tree `out` the images of the baked galaxies of the manifest only. Then
    `hero_task` writes the hero picture of each baked galaxy (of `only`)
    that has none, such as one baked before the bake wrote them: a failed
    one leaves the map, and the next run tries it again."""
    tokens = {e["token"] for e in manifest}
    if len(tokens) != 1:
        raise ValueError(f"a manifest has one token, not {sorted(tokens)}")
    token = tokens.pop()
    state = bake_state.BakeState(state_dir, writer=True)
    baked, unbaked = state.latest(token)
    done = {
        e["id"]
        for e in manifest
        if e["id"] in baked and (out / images.CARD_PATH.format(id=e["id"])).exists()
    }
    pruned = images.prune_images(out, done)
    level1 = {
        i
        for i, r in unbaked.items()
        if r["outcome"] in (bake_state.NOT_DETECTED, bake_state.MASKED)
    }
    known = images.defects()
    defects = {e["id"]: [d.kind for d in known.get(e["pgc"], ())] for e in manifest}
    todo = [
        e
        for e in manifest
        if e["id"] not in done | level1 and (not only or e["name"] in only)
    ]
    logger.info(
        "%d to bake, %d done and %d not detected or masked before; images of %d others deleted",
        len(todo),
        len(done),
        len(level1),
        len(pruned),
    )
    outcomes = Counter()
    with closing(results(task, todo, workers)) as stream:
        for count, (entry, record) in enumerate(stream, 1):
            if "outcome" in record:
                outcomes[record["outcome"]] += 1
                for path in (images.CARD_PATH, images.MAP_PATH, images.HERO_PATH):
                    (out / path.format(id=entry["id"])).unlink(missing_ok=True)
                state.add(record)
                logger.warning(
                    "%d/%d %s %s: %s",
                    count,
                    len(todo),
                    entry["name"],
                    record["outcome"],
                    record["error"],
                )
                continue
            outcomes["baked"] += 1
            record["known_defects"] = defects[entry["id"]]
            state.add(record)
            logger.info(
                "%d/%d %s %.0f s, %s, flags %s",
                count,
                len(todo),
                record["name"],
                record["seconds"],
                record["bytes"],
                ", ".join(f["kind"] for f in record["flags"]) or "none",
            )
    baked, unbaked = state.latest(token)
    if hero_task is not None:
        scope = [
            e for e in manifest if e["id"] in baked and (not only or e["name"] in only)
        ]
        _heroes(scope, baked, hero_task, out, workers)
    needed = sorted(
        {
            f"{region} {brick}"
            for r in unbaked.values()
            if r["outcome"] == bake_state.NEEDS_BRICKS
            for region, brick in r["bricks"]
        }
    )
    (state_dir / bake_state.NEEDED_BRICKS).write_text(
        "".join(f"{line}\n" for line in needed)
    )
    logger.info(
        "%s; %d bricks needed (%s)",
        ", ".join(f"{n} {kind}" for kind, n in sorted(outcomes.items())) or "none",
        len(needed),
        bake_state.NEEDED_BRICKS,
    )


def _heroes(
    entries: list[dict],
    baked: dict[int, dict],
    task: Callable[[dict], dict],
    out: Path,
    workers: int,
) -> None:
    """`task` on each of the baked `entries` with a card under `out` and no
    hero picture, given its record in `baked`."""
    heroless = [
        e | {"baked": baked[e["id"]]}
        for e in entries
        if (out / images.CARD_PATH.format(id=e["id"])).exists()
        and not (out / images.HERO_PATH.format(id=e["id"])).exists()
    ]
    failed = 0
    with closing(results(task, heroless, workers)) as stream:
        for entry, result in stream:
            if "error" in result:
                failed += 1
                logger.warning("%s hero picture: %s", entry["name"], result["error"])
    logger.info("%d hero pictures written, %d failed", len(heroless) - failed, failed)


def _read_manifest(path: Path) -> list[dict]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt") as f:
            return json.load(f)
    return json.loads(path.read_text())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--sga", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--mosaics", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--keep-mosaics", action="store_true")
    parser.add_argument(
        "--structure",
        type=Path,
        default=SOURCES_CATALOGUES_DIR / "galaxy-structure",
        help="The galaxy-structure downloads: ring tables, dust maps and the"
        " files of fixed images.",
    )
    parser.add_argument(
        "--only", nargs="*", default=(), help="Names of the manifest to bake."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    tier = next(
        c.distribution
        for c in load_catalogues("galaxy-structure")
        if c.key == "legacy-dr11"
    )
    _load_sga(args.sga)
    _brick_tables(args.legacy)
    run(
        _read_manifest(args.manifest),
        functools.partial(bake_one, args=args, tier=tier),
        args.out,
        args.state,
        args.workers,
        args.only,
        functools.partial(hero_one, args=args, tier=tier),
    )


if __name__ == "__main__":
    main()
