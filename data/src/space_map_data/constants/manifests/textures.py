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
import math
import re
from collections import Counter
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

import yaml

from space_map_data.constants.manifests import check_observers, join_credits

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
_HEIGHT_TYPE = "cylindrical_displacement"
# What an instrument layer shows. The frontend groups the maps of a body by it.
# A `historical` map is an old one, shown for its history: better ones replaced it.
LAYER_KINDS = (
    "visible",
    "ultraviolet",
    "infrared",
    "radar",
    "composition",
    "relief",
    "fields",
    "geology",
    "historical",
)
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
# A key of the frontend's unit names, such as `metres_per_second_squared`.
_UNIT = re.compile(r"[a-z]+(_[a-z]+)*")
_COLOUR = re.compile(r"#[0-9a-f]{6}")
# The grey that the ingest gives ground with no data (`config.NO_DATA_RGB`).
_UNMAPPED = "#484848"


def _is_text(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _check_scale(scale: object, where: str) -> None:
    """Check what the colours of a layer mean: `stops` of ``[value,
    "#rrggbb"]`` in ascending order, with their `unit` unless they are pure
    numbers. With `log: true` the colours between two stops, and the legend, go
    by the logarithm of the value. Or, for a ramp with no numbers, the slugs of
    its two `ends` with its evenly spaced `colours`. Or, for a map of units, the
    `classes` that the legend names: each has a `colour`, and a `label` as the
    source writes it."""
    if isinstance(scale, dict) and set(scale) - {"unit", "log"} == {"stops"}:
        if "unit" in scale and not _is_text(scale["unit"], _UNIT):
            raise ValueError(f"{where}: scale unit {scale['unit']!r} is not a unit key")
        stops = scale["stops"]
        if not isinstance(stops, list) or not all(
            isinstance(stop, list)
            and len(stop) == 2
            and type(stop[0]) in (int, float)
            and math.isfinite(stop[0])
            for stop in stops
        ):
            raise ValueError(f"{where}: a scale stop is [value, colour]")
        values = [value for value, _ in stops]
        if any(low >= high for low, high in pairwise(values)):
            raise ValueError(f"{where}: the scale stops do not ascend")
        if "log" in scale and (scale["log"] is not True or values[:1] <= [0]):
            raise ValueError(f"{where}: a `log: true` scale has stops above 0")
        colours = [colour for _, colour in stops]
    elif isinstance(scale, dict) and set(scale) == {"ends", "colours"}:
        ends, colours = scale["ends"], scale["colours"]
        if (
            not isinstance(ends, list)
            or len(ends) != 2
            or not all(_is_text(end, _SLUG) for end in ends)
        ):
            raise ValueError(f"{where}: the scale ends are two slugs")
    elif isinstance(scale, dict) and set(scale) == {"classes"}:
        classes = scale["classes"]
        if not isinstance(classes, list) or not all(
            isinstance(unit, dict)
            and set(unit) == {"colour", "label"}
            and isinstance(unit["label"], str)
            and unit["label"].strip()
            for unit in classes
        ):
            raise ValueError(f"{where}: a scale class has a `colour` and a `label`")
        colours = [unit["colour"] for unit in classes]
    else:
        raise ValueError(
            f"{where}: a scale has `stops`, `ends` and `colours`, or `classes`"
        )
    if (
        not isinstance(colours, list)
        or len(colours) < 2
        or not all(_is_text(colour, _COLOUR) for colour in colours)
    ):
        raise ValueError(f"{where}: a scale needs two or more `#rrggbb` colours")


_VALUE_FORMS = (
    "sample",
    "column",
    "dataset",
    "sum_of",
    "label",
    "facets",
    "harmonics",
    "gravity",
    "band_depth",
)
_VALUE_OPTIONS = {
    "scale",
    "nodata",
    "max",
    "header_bytes",
    "south_first",
    "corners",
    "blank_lats",
    "ends",
}


# A pyramid reads a map of values in parts, from samples stored in one block.
_TILED_VALUES = {
    "shape",
    "sample",
    "header_bytes",
    "south_first",
    "scale",
    "nodata",
    "ends",
}
# Keys the pyramid of values does not read.
_UNTILED_KEYS = {
    "grid",
    "masks",
    "reduced",
    "insets",
    "brightness",
    "patches",
    "tiles_ocean",
}


def _check_reduced(entry: dict, where: str) -> None:
    """Check how the downloader reduces a TIFF of values that is far larger than
    any map drawn from it. It takes one row of every `step`, and the mean of as
    many columns. Samples at the `nodata` value or outside the `valid` range,
    [lowest, highest], are no data."""
    if "reduced" not in entry:
        return
    reduced = entry["reduced"]
    if not isinstance(reduced, dict) or set(reduced) - {"valid"} != {"step", "nodata"}:
        raise ValueError(
            f"{where}: `reduced` has a `step`, a `nodata` and maybe a `valid` range"
        )
    if type(reduced["step"]) is not int or reduced["step"] < 2:
        raise ValueError(f"{where}: the `step` of `reduced` is a number of rows")
    if "valid" in reduced and (
        len(reduced["valid"]) != 2 or reduced["valid"][0] >= reduced["valid"][1]
    ):
        raise ValueError(f"{where}: `valid` is [lowest, highest]")
    if not entry.get("colour_from_scale") or "download_url" not in entry:
        raise ValueError(
            f"{where}: `reduced` needs `colour_from_scale` and a `download_url`"
        )


def _check_values(layout: object, where: str) -> None:
    """Check how a file that is not a GeoTIFF stores its values: `shape` as
    rows and columns, with the numpy type of a `sample`, or the `column` of a
    text that has a line for each cell, with commas or spaces, or the `dataset`
    of a netCDF-4 file with a value on each corner of its cells, or `sum_of`: the
    datasets of such a file with a value for each cell, which are added up. Or
    `label: pds3` for a file whose label says it, or the `facets` of a shape
    model: the column of a FITS table that also has their LATITUDE and LONGITUDE.
    Or, for a model of spherical harmonics, the `harmonics` of a magnetic field:
    the `radius_km` of its sphere, and the `altitude_km` over it where the radial
    field is drawn, or the strength of the whole field with `strength: true`. An
    `epoch` is the year to draw of the International Geomagnetic Reference Field.
    Or the `gravity` of a PDS SHADR file or of a `.gfc` file: the `max_degree`
    that is drawn, as a free-air anomaly in Gal, against the pull of a sphere or
    of the `ellipsoid` that it names.
    Or the `band_depth` of an absorption in scans of New Horizons LEISA: the
    `band_um` and the `continuum_um` it is measured against, as wavelengths from
    and to, the `filter_deg` that the scans are blurred to on the ground, and the
    `noise` of the depth in each scan. The `grid` has a row for each scan: its
    cube, its wavelengths and its geometry.

    A GeoTIFF says how it is stored, so its `values` have only a `scale` or the
    `ends`.

    Optional are `scale`, `nodata`, the `max` above which a stored value is no
    data, the `header_bytes` before the samples, `south_first` for rows that
    start at the south pole, `corners: true` for a `column` or a `sample` with a
    value on each corner of the cells, `blank_lats` for the bands of latitude
    that nothing saw, as [south, north], and the values at the `ends` of a scale
    that has no numbers."""
    if not isinstance(layout, dict) or (
        not set() < set(layout) <= {"scale", "ends"}
        and (
            set(layout) - _VALUE_OPTIONS
            not in [{"shape", form} for form in _VALUE_FORMS]
            or len(layout["shape"]) != 2
        )
    ):
        raise ValueError(
            f"{where}: `values` has a `shape`, and one of {', '.join(_VALUE_FORMS)}"
        )
    if layout.get("label", "pds3") != "pds3":
        raise ValueError(f"{where}: the `label` of `values` is `pds3`")
    if "corners" in layout and not layout.keys() & {"column", "sample"}:
        raise ValueError(f"{where}: `corners` is for a `column` or a `sample`")
    if layout.keys() & {"corners", "dataset"} and layout.keys() & {"nodata", "max"}:
        raise ValueError(
            f"{where}: values on corners are averaged, so they take no `nodata` or `max`"
        )
    if any(south >= north for south, north in layout.get("blank_lats", [])):
        raise ValueError(f"{where}: `blank_lats` are pairs of [south, north]")
    if "harmonics" in layout and set(layout["harmonics"]) - {"strength", "epoch"} != {
        "radius_km",
        "altitude_km",
    }:
        raise ValueError(f"{where}: `harmonics` has a `radius_km` and `altitude_km`")
    if "gravity" in layout and (
        set(layout["gravity"]) - {"ellipsoid"} != {"max_degree"}
        or layout["gravity"].get("ellipsoid", "GRS80") != "GRS80"
    ):
        raise ValueError(
            f"{where}: `gravity` has a `max_degree`, and maybe `ellipsoid: GRS80`"
        )
    if "band_depth" in layout and set(layout["band_depth"]) != {
        "band_um",
        "continuum_um",
        "filter_deg",
        "noise",
    }:
        raise ValueError(
            f"{where}: `band_depth` has `band_um`, `continuum_um`, `filter_deg` "
            "and `noise`"
        )
    if "band_depth" in layout and any(
        low >= high
        for low, high in (
            layout["band_depth"]["band_um"],
            layout["band_depth"]["continuum_um"],
        )
    ):
        raise ValueError(f"{where}: `band_um` and `continuum_um` are [low, high]")
    if "ends" in layout and (
        len(layout["ends"]) != 2 or layout["ends"][0] == layout["ends"][1]
    ):
        raise ValueError(f"{where}: the `ends` of `values` are two values")


def _check_sheet(sheet: dict, where: str) -> None:
    """Check how a scanned sheet is placed on the globe. `crop` is the box of
    the map in pixels (left, top, right, bottom), and `turn` how far the map is
    turned clockwise on the sheet, in degrees.

    An equirectangular map (no `projection`) or a `mercator` one covers its
    `lat_range` and its `lon_range`, which is the whole turn from -180 if it is
    left out. A round map has the [longitude, latitude] of its `centre`: it is
    `orthographic`, half of the globe as seen from far away, or `stereographic`
    about a pole, down to the other end of its `lat_range`. The ground near the
    limb of an orthographic map is a few pixels wide: `reach` is how far from
    the centre, in degrees, the map is used. `blank_columns` are runs of columns
    of the sheet that hold no map, as [first, last]. A run with `first` past
    `last` goes over the edge of the sheet."""
    projection = sheet.get("projection")
    if "crop" not in sheet or len(sheet["crop"]) != 4:
        raise ValueError(f"{where}: a chart needs the `crop` box of its map")
    if projection not in (None, "mercator", "orthographic", "stereographic"):
        raise ValueError(f"{where}: unknown projection {projection!r}")
    needed = {
        "orthographic": {"centre"},
        "stereographic": {"centre", "lat_range"},
    }.get(projection, {"lat_range"})
    if lacking := needed - sheet.keys():
        raise ValueError(f"{where}: a chart needs a `{min(lacking)}`")
    if "centre" in sheet and "centre" not in needed:
        raise ValueError(f"{where}: `centre` is for a round map")
    if "reach" in sheet and projection != "orthographic":
        raise ValueError(f"{where}: `reach` is for an orthographic map")
    if projection == "stereographic" and sheet["centre"][1] not in sheet["lat_range"]:
        raise ValueError(f"{where}: a stereographic map is about a pole")
    if "centre" not in needed and sheet.get("turn", 0) % 180:
        raise ValueError(f"{where}: only a round map is turned by any angle")
    runs = sheet.get("blank_columns", [])
    if not isinstance(runs, list) or not all(
        isinstance(run, list)
        and len(run) == 2
        and all(type(column) is int and column >= 0 for column in run)
        for run in runs
    ):
        raise ValueError(f"{where}: `blank_columns` are runs of [first, last] columns")


def _check_chart(entry: dict, where: str) -> None:
    """Check a map that is drawn from scanned sheets. Each of its other
    `sheets` fills the ground that the ones before it leave blank, in their
    colours with `match_tones`."""
    if not entry.keys() & {
        "crop",
        "projection",
        "sheets",
        "match_tones",
        "blank_columns",
    }:
        return
    if entry.get("colour_from_scale"):
        raise ValueError(f"{where}: a chart has its own colours")
    if "match_tones" in entry and "sheets" not in entry:
        raise ValueError(f"{where}: `match_tones` needs other `sheets`")
    if refining := entry.keys() & {"insets", "brightness"}:
        raise ValueError(f"{where}: a chart takes no `{min(refining)}`")
    for sheet in (entry, *entry.get("sheets", [])):
        _check_sheet(sheet, where)


def _check_units(entry: dict, where: str) -> None:
    """Check a map of units from the zip of its publication: the `member` that
    is the map, as a picture or as a shapefile. A shapefile has the `column`
    with the unit of a shape, the `colours` by unit, and maybe the `bounds` of
    the globe (west, south, east, north) in its own coordinates. The legend has
    a class for each unit with a colour, but not for ground marked as not
    mapped, which is grey."""
    if "units" not in entry:
        return
    units = entry["units"]
    if not isinstance(units, dict) or set(units) - {"bounds"} not in (
        {"member"},
        {"member", "column", "colours"},
    ):
        raise ValueError(
            f"{where}: `units` has a `member`, and maybe a `column` and `colours`"
        )
    if entry.get("tiles") is not False:
        raise ValueError(f"{where}: `units` needs `tiles: false`")
    if "colours" not in units:
        return
    colours = list(units["colours"].values())
    if not all(_is_text(colour, _COLOUR) for colour in colours):
        raise ValueError(f"{where}: the colour of a unit is `#rrggbb`")
    classes = ((entry.get("layer") or {}).get("scale") or {}).get("classes", [])
    named = Counter(unit["colour"] for unit in classes)
    drawn = Counter(colour for colour in colours if colour != _UNMAPPED)
    if named != drawn:
        raise ValueError(
            f"{where}: the scale classes are not the units, by colour: "
            f"{sorted((named - drawn) + (drawn - named))}"
        )


def _check_datum(datum: object, absolute_radius: bool, where: str) -> None:
    """Check the ellipsoid that the heights of a relief are measured from.
    Without one, a map of distances from the centre shows the flattening."""
    if (datum is not None) != absolute_radius:
        raise ValueError(f"{where}: `datum` goes with `absolute_radius: true`")
    if datum is not None and not (
        isinstance(datum, dict)
        and set(datum) == {"equatorial_radius_km", "polar_radius_km"}
        and all(type(km) in (int, float) and km > 0 for km in datum.values())
    ):
        raise ValueError(
            f"{where}: a `datum` has an `equatorial_radius_km` and a `polar_radius_km`"
        )


def check_heights(entry: dict, where: str) -> None:
    """Check what an entry says of the gaps in its heights: `null_km`, the
    height the globe stands at where there is none, or `repair_gaps: true`,
    which takes gaps of a few pixels from the ground around them."""
    keys = entry.keys() & {"null_km", "repair_gaps"}
    if not keys:
        return
    if entry.get("type") != _HEIGHT_TYPE or len(keys) > 1:
        raise ValueError(f"{where}: `null_km` or `repair_gaps` is for a height map")
    if "repair_gaps" in entry:
        if entry["repair_gaps"] is not True:
            raise ValueError(f"{where}: `repair_gaps` is true or left out")
        return
    if type(entry["null_km"]) not in (int, float):
        raise ValueError(f"{where}: `null_km` is a height in km")
    # Both blend heights, and the tiles of a patch need blue for them.
    if extra := entry.keys() & {"insets", "patches"}:
        raise ValueError(f"{where}: `null_km` with `{min(extra)}`")


def check_layer(entry: dict, where: str) -> None:
    """Check the `variant` of an entry, and its `layer` if it is an instrument
    layer: a map that the reader chooses, and that is never the default or a
    licence fallback.

    A `relief` layer is the body's height map, recoloured by the frontend. It
    is on the entry of the height map and has no files of its own. Its `scale`
    is the ramp to draw, in km from the zero of the height map, or from the
    ellipsoid of its `datum` where the map holds distances from the centre."""
    layer = entry.get("layer")
    coloured = entry.get("colour_from_scale")
    if "values" in entry:
        _check_values(entry["values"], where)
        if not coloured:
            raise ValueError(f"{where}: `values` needs `colour_from_scale`")
    _check_reduced(entry, where)
    if "masks" in entry and not (coloured and isinstance(entry["masks"], list)):
        raise ValueError(f"{where}: `masks` are files, for a map of values")
    _check_chart(entry, where)
    _check_units(entry, where)
    if "dead_columns" in entry and not (coloured and entry.get("tiles") is False):
        raise ValueError(
            f"{where}: `dead_columns` is for a map of values with `tiles: false`"
        )
    if coloured and "dead_column" in entry:
        raise ValueError(f"{where}: gaps in values are their `nodata`")
    variant = entry.get("variant")
    # A slug has no underscore, so it cannot end in the suffix of a sibling.
    if variant is not None and not _is_text(variant, _SLUG):
        raise ValueError(f"{where}: variant {variant!r} is not a slug")
    if "fallback_only" in entry and (
        entry["fallback_only"] is not True or variant is None or layer is not None
    ):
        raise ValueError(
            f"{where}: `fallback_only: true` is for a map with a `variant`, not a layer"
        )
    if "flat_only" in entry and (
        entry["flat_only"] is not True
        or entry.get("type") != "cylindrical"
        or variant is not None
    ):
        raise ValueError(f"{where}: `flat_only: true` is for the best map of a body")
    if layer is None:
        if coloured:
            raise ValueError(f"{where}: `colour_from_scale` is for a layer")
        return
    relief = isinstance(layer, dict) and layer.get("kind") == "relief"
    optional = {"scale", "datum"} if relief else {"scale"}
    if not isinstance(layer, dict) or set(layer) - optional != {"kind", "name"}:
        raise ValueError(f"{where}: a layer has a `kind`, a `name` and maybe a `scale`")
    if layer["kind"] not in LAYER_KINDS:
        raise ValueError(
            f"{where}: layer kind {layer['kind']!r} is not one of {LAYER_KINDS}"
        )
    if not _is_text(layer["name"], _SLUG):
        raise ValueError(f"{where}: layer name {layer['name']!r} is not a slug")
    scale = layer.get("scale")
    if "scale" in layer:
        _check_scale(scale, where)
    if relief != (entry.get("type") == _HEIGHT_TYPE):
        raise ValueError(f"{where}: a relief layer is on a height map, and no other is")
    if relief:
        if scale is None or scale.get("unit") != "kilometre":
            raise ValueError(f"{where}: a relief layer needs a `scale` in kilometres")
        if "log" in scale:
            raise ValueError(f"{where}: the scale of a relief layer is not `log`")
        if entry.get("tiles") == TILES_ONLY:
            # The metadata of the bundle comes from the entry of the tiers.
            raise ValueError(f"{where}: a relief layer is on the entry of the tiers")
        if coloured:
            raise ValueError(f"{where}: `colour_from_scale` is not for a relief")
        _check_datum(layer.get("datum"), bool(entry.get("absolute_radius")), where)
        return
    if coloured and (scale is None or "classes" in scale):
        raise ValueError(f"{where}: `colour_from_scale` needs a `scale` of values")
    form = entry.get("values", {}).keys()
    if coloured and "grid" in entry and not form & {"label", "band_depth"}:
        raise ValueError(f"{where}: a `grid` of values needs their `label`")
    if "band_depth" in form:
        noise = entry["values"]["band_depth"]["noise"]
        scans = entry.get("grid")
        if (
            not scans
            or not isinstance(noise, list)
            or [len(scan) for scan in scans] != [3] * len(noise)
        ):
            raise ValueError(
                f"{where}: `band_depth` needs a `grid` with 3 files for each `noise`"
            )
        if entry["file"] != scans[0][0]:
            raise ValueError(f"{where}: `file` is the first of the `grid`")
    if (
        coloured
        and "ends" in scale
        and "ends" not in form
        and ("band_depth" in form or "reduced" in entry)
    ):
        raise ValueError(f"{where}: a `scale` with `ends` needs `ends` of `values`")
    if "ends" in entry.get("values", {}) and "ends" not in (scale or {}):
        raise ValueError(f"{where}: `ends` of `values` need a `scale` with `ends`")
    if coloured and entry.get("tiles") is not False:
        if entry.get("tiles") == TILES_EXTERNAL:
            raise ValueError(f"{where}: `colour_from_scale` has no other builder")
        if untiled := (form - _TILED_VALUES) | (entry.keys() & _UNTILED_KEYS):
            raise ValueError(
                f"{where}: `colour_from_scale` with `{min(untiled)}` needs `tiles: false`"
            )
    if variant is None:
        raise ValueError(f"{where}: a layer needs a `variant`")
    if entry.get("type") != "cylindrical" or entry.get("tiles") == TILES_ONLY:
        raise ValueError(f"{where}: a layer is a `cylindrical` map with tiers")


def check_impressions(entries: list[dict]) -> None:
    """Raise when an extrasolar body has more than one surface map that an
    artist made. Its glow, clouds and water go with the one map."""
    maps = Counter(
        entry["body"]
        for entry in entries
        if entry.get("artist_impression")
        and entry.get("type") in _RANKED_TYPES
        and builds_tiers(entry)
        and entry["body"].startswith("x-")
    )
    if extra := sorted(body for body, count in maps.items() if count > 1):
        raise ValueError(f"more than one artist's impression of {', '.join(extra)}")


def builds_tiers(entry: dict) -> bool:
    """Whether the entry exports the whole-globe ``{tier}.webp`` files."""
    return not entry.get("skip") and entry.get("tiles") != TILES_ONLY


def source_layers(entry: dict) -> list[dict]:
    """Every raster an entry names: its own, then the layers that refine it in
    a pyramid. ``sheets`` fill the ground that a chart leaves blank, ``insets``
    replace the map over the band each one covers,
    ``brightness`` layers replace only its fine detail, and the files of its
    ``patches`` take the pyramid deeper over a small area."""
    return [
        *frame_layers(entry),
        *(entry.get("sheets") or []),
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
            where = f"{manifest.name}: {entry.get('body')!r}"
            join_credits(entry, where)
            check_observers(entry, where)
            check_layer(entry, where)
            check_heights(entry, where)
            entry["_source_dir"] = source_dir
        entries.extend(valid)
    check_impressions(entries)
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


# These mark a bundle that is not its body's default map: a fallback
# (`naif-299_alt-usgs`) or an instrument layer (`naif-299_layer-emissivity`).
ALT_INFIX = "_alt-"
LAYER_INFIX = "_layer-"


def bundle_id(entry: dict, is_best: bool) -> str | None:
    """Export directory name for one manifest entry.

    The best map of a body keeps the body's own id, so ranking a new map above
    an old one doesn't move the old bundle. Anything else needs a ``variant``
    slug to be told apart: `check_layer` requires it of a layer, and a map
    without one is dropped.
    """
    body = entry["body"]
    if is_best:
        return body
    variant = entry.get("variant")
    if entry.get("layer"):
        return f"{body}{LAYER_INFIX}{variant}"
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
    ties keep manifest order. An instrument layer does not compete: it always
    sits beside the best map. Only plain and monthly cylindrical maps compete —
    the sibling layers (clouds, night, specular, displacement) are one per body
    by construction. Raises on a file or a body's variant that two maps have.
    """
    by_body: dict[str, list[dict]] = {}
    result: dict[str, str] = {}
    variants: set[tuple[str, str]] = set()

    def place(entry: dict, is_best: bool) -> None:
        if (name := bundle_id(entry, is_best)) is None:
            return
        if entry["file"] in result:
            raise ValueError(f"{entry['file']}: the file of two maps")
        result[entry["file"]] = name
        if variant := entry.get("variant"):
            if (entry["body"], variant) in variants:
                raise ValueError(f"{entry['body']}: two maps of variant {variant!r}")
            variants.add((entry["body"], variant))

    for entry in entries:
        if not builds_tiers(entry) or entry.get("type") not in _RANKED_TYPES:
            continue
        if entry.get("layer"):
            place(entry, is_best=False)
            continue
        by_body.setdefault(entry["body"], []).append(entry)
    for ranked in by_body.values():
        ranked.sort(key=lambda e: -(e.get("preference") or 0))
        for position, entry in enumerate(ranked):
            place(entry, is_best=position == 0)
    return result
