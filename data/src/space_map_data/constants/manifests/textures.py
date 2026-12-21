"""Texture download manifests, merged into one entry list.

Layout under ``textures/`` mirrors the download dir it describes: the root
manifest covers flat per-body surface textures in ``surfaces/``, and each
manually-staged asset (``star-map/``, ``night/earth/``, ``displacement/moon/``,
…) carries its own manifest at the directory holding its files — so a source
directory can be recovered from its manifest's own path, now that manifests no
longer sit next to their bytes.

``clouds/`` and ``rings/`` are excluded — they use their own downloader-written
metadata files, not hand-curated ones.
"""

import logging
from collections.abc import Iterator
from pathlib import Path

import yaml

from space_map_data.constants.manifests import check_observers

logger = logging.getLogger(__name__)

MANIFESTS_DIR = Path(__file__).parent / "textures"
MANIFEST_NAME = "download-metadata.yaml"
# The root manifest's entries are the only ones whose files don't live in the
# directory the manifest mirrors.
SURFACES_SUBDIR = "surfaces"
# The map types where one body can have several candidates worth keeping.
_RANKED_TYPES = ("cylindrical", "cylindrical_monthly")
# `tiles:` value of an entry that feeds its bundle's tile pyramid and nothing
# else, in place of the entry the tiers come from.
TILES_ONLY = "only"
# `tiles:` value of an entry whose bundle's pyramid has a builder of its own
# outside the ingest, which keeps it as it is.
TILES_EXTERNAL = "external"


def builds_tiers(entry: dict) -> bool:
    """Whether the entry exports the whole-globe ``{tier}.webp`` files."""
    return not entry.get("skip") and entry.get("tiles") != TILES_ONLY


def source_layers(entry: dict) -> list[dict]:
    """Every raster an entry names: its own, then the layers that refine it in
    a pyramid. ``insets`` replace it over the band each one covers,
    ``brightness`` layers replace only its fine detail, and the files of its
    ``patches`` take the pyramid deeper over a small area."""
    return [
        *frame_layers(entry),
        *(entry.get("insets") or []),
        *(entry.get("brightness") or []),
        *patch_files(entry),
    ]


_MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)


def frame_layers(entry: dict) -> list[dict]:
    """The layer of each frame of a ``cylindrical_monthly`` entry; any other
    entry as its one layer.

    The ``frames`` of an entry (default 12) split the year into equal parts
    from January. Its file, ``grid`` and ``download_dir`` name the files of a
    frame with ``{frame}`` (from 1), and with ``{month}`` and ``{month_name}``
    of the first month of the frame.
    """
    if entry.get("type") != "cylindrical_monthly":
        return [entry]
    count = entry.get("frames", 12)
    if 12 % count:
        raise ValueError(f"{entry.get('file')}: {count} frames do not split a year")
    layers = []
    for frame in range(1, count + 1):
        month = (frame - 1) * 12 // count + 1
        names = {
            "frame": frame,
            "month": month,
            "month_name": _MONTH_NAMES[month - 1],
        }
        layer = dict(entry)
        if "grid" in entry:
            layer["grid"] = [
                [name.format(**names) for name in row] for row in entry["grid"]
            ]
        else:
            layer["file"] = entry["file"].format(**names)
        if "download_dir" in entry:
            layer["download_dir"] = entry["download_dir"].format(**names)
        layers.append(layer)
    return layers


def patch_files(entry: dict) -> list[dict]:
    """The rasters of every patch of an entry."""
    return [file for patch in entry.get("patches") or [] for file in patch["files"]]


def _corner(degrees: int, width: int) -> str:
    """A quad corner as file names state it: zero-padded, minus for west and
    south, no sign otherwise."""
    return f"{'-' if degrees < 0 else ''}{abs(degrees):0{width}d}"


def _layer_cells(layer: dict) -> list[list[tuple[str, str | None]]]:
    """``(file, download link)`` for each file of a layer, as rows north to
    south and each row west to east. A link is the file itself, or a zip
    archive that holds it."""
    prefix = f"{layer['dir']}/" if layer.get("dir") else ""
    if "quads" in layer:
        # A regular grid of square quads, each named by its south-west corner.
        quads = layer["quads"]
        step = quads["step_deg"]
        south, north = layer["lat_range"]
        west = int(layer.get("lon_at_left_deg", -180))
        rows = []
        for lat in range(north - step, south - 1, -step):
            row = []
            for lon in range(west, west + 360, step):
                names = {"lon": _corner(lon, 3), "lat": _corner(lat, 2)}
                archive = quads.get("archive")
                row.append(
                    (
                        prefix + quads["file"].format(**names),
                        archive.format(**names) if archive else None,
                    )
                )
            rows.append(row)
        return rows
    if "grid" in layer:
        base = layer.get("download_dir")
        return [
            [(prefix + name, f"{base}/{name}" if base else None) for name in row]
            for row in layer["grid"]
        ]
    return [[(prefix + layer["file"], layer.get("download_url"))]]


def layer_grid(layer: dict) -> list[list[str]]:
    """The files of a layer, relative to the entry's source directory: rows
    north to south, each row west to east."""
    return [[name for name, _ in row] for row in _layer_cells(layer)]


def layer_files(layer: dict) -> list[tuple[str, str | None]]:
    """``(file, download link)`` for each file of a layer."""
    return [cell for row in _layer_cells(layer) for cell in row]


def load_entries(textures_dir: Path) -> list[dict]:
    """Every texture entry, stamped with ``_source_dir`` (its files' directory,
    resolved under ``textures_dir``)."""
    entries: list[dict] = []
    for manifest, source_dir in _manifests(textures_dir):
        bodies = (yaml.safe_load(manifest.read_text()) or {}).get("bodies") or []
        valid = [entry for entry in bodies if isinstance(entry, dict)]
        if len(valid) != len(bodies):
            logger.warning(
                "Dropping %d empty/invalid body entries from %s",
                len(bodies) - len(valid),
                manifest.relative_to(MANIFESTS_DIR.parent),
            )
        for entry in valid:
            check_observers(entry, f"{manifest.name}: {entry.get('body')!r}")
            entry["_source_dir"] = source_dir
        entries.extend(valid)
    return entries


def _manifests(textures_dir: Path) -> Iterator[tuple[Path, Path]]:
    """Each manifest with the directory its entries' files live in."""
    yield MANIFESTS_DIR / MANIFEST_NAME, textures_dir / SURFACES_SUBDIR
    # Depth 1 is a bodyless asset (star-map/), depth 2 a per-body one
    # (night/earth/).
    extra = sorted(
        list(MANIFESTS_DIR.glob(f"*/{MANIFEST_NAME}"))
        + list(MANIFESTS_DIR.glob(f"*/*/{MANIFEST_NAME}"))
    )
    for manifest in extra:
        yield manifest, textures_dir / manifest.parent.relative_to(MANIFESTS_DIR)


# Suffix marking a bundle that is not its body's best map: `naif-299_alt-usgs`.
# Parallel to the `_clouds` / `_night` sibling convention, so the loaders that
# already split siblings off a body's own directory keep working.
ALT_INFIX = "_alt-"


def bundle_id(entry: dict, is_best: bool) -> str | None:
    """Export directory name for one manifest entry.

    The best map of a body keeps the body's own id, so ranking a new map above
    an old one doesn't move the old bundle. Anything below it needs a
    ``variant`` slug to be told apart; without one there is nowhere to put it
    and the entry is dropped.
    """
    body = entry["body"]
    if is_best:
        return body
    variant = entry.get("variant")
    if not variant:
        logger.warning(
            "%s: ranked below the best map of %s but names no variant, dropping",
            entry.get("file"),
            body,
        )
        return None
    return f"{body}{ALT_INFIX}{variant}"


def rank_by_body(entries: list[dict]) -> dict[str, str]:
    """``{manifest file: bundle id}`` for every surface entry worth processing.

    Entries are ranked per body by ``preference`` (default 0), highest first;
    ties keep manifest order. Only plain and monthly cylindrical maps compete —
    the sibling layers (clouds, night, specular, displacement) are one per body
    by construction.
    """
    by_body: dict[str, list[dict]] = {}
    for entry in entries:
        if not builds_tiers(entry) or entry.get("type") not in _RANKED_TYPES:
            continue
        by_body.setdefault(entry["body"], []).append(entry)
    result: dict[str, str] = {}
    for ranked in by_body.values():
        ranked.sort(key=lambda e: -(e.get("preference") or 0))
        for position, entry in enumerate(ranked):
            name = bundle_id(entry, is_best=position == 0)
            if name is not None:
                result[entry["file"]] = name
    return result
