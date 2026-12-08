"""The 3D shapes of the nebulae (`extrasolar/nebulae/shapes`).

The export fits every shape from the downloads (`shapes.build.fitted`). It
finds the shape's Extended row by its HASH id, else its Green name, and scales
the shape to the row's adopted distance: x and y by the adopted distance over
the shape's `reference_distance_pc`, z too where `depth_scales_with_distance`.
The header then gives the adopted distance as `reference_distance_pc` and the
source's as `scaled_from_pc`, and the nebula's `id`. A shape with no Extended
row or no adopted distance is left out, and so is a second shape of one
nebula.

The band totals are observed fluxes, and a client dims the intrinsic light by
the dust from the camera. So the export takes the extinction out of each total
with the one the shape's source states (`extinction` in its header), else, for
a planetary nebula, with the E(B-V) of Frew et al. 2016 in its Extended row.
It converts it to A0 at 550 nm (`a0` in the header; `a0_of`) and each band
through the ZGR23 curve of the app's dust (`emission/lines.py`), the mean of its
lines: the total gets the intrinsic `flux_cgs`, `observed` false and
`extinction_mag`. A shape with neither keeps its observed totals (`observed`
true) and an `extinction` of null.

A shape with an H-beta band and no H-alpha band gets an H-alpha band with the
H-beta band's shares (`follows`), where its Extended row has Frew et al. 2016's
H-alpha surface brightness: the light that the nebula's render row draws. Its
total is our flux from it (`nebulae.frew_halpha`), already free of extinction,
with Frew's catalogue as its `source`, and the header `assumes` HALPHA_ASSUMES.
So the shape takes over from the render row with the same H-alpha light.

Each total and stated extinction lists its `works`, which the credits name too
(`work_credits`), so a client credits the papers behind a shape's light.

Each file is served gzipped at SHAPE_PATH, the section's token in its header.
A split shape's coarse file names its detail files in `regions`. The section
lists each nebula with a shape and its whole or coarse file (`index`), so a
client finds the shapes near the camera with no tile read. It also gives each
line's display flux, colour and K (`lines.line_table`), and the lines of the
render rows' light (`sprite_lines`, energy over H-alpha), so a client colours
the shapes and the sprites by line.

The Extended tiles get FIELDS: the name of the nebula's whole or coarse file,
its `kind` and its source, null for a nebula with no shape, the IDs of its
parts (`nebulae.PARTS`), null for none, the works that it cites
(`nebulae.cited`) and its families (`nebulae.family_masks`), which the
metadata counts.
"""

import gzip
import hashlib
import logging
import re
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.emission import lines
from space_map_data.export.credit_kind import CATALOGUE, PAPER
from space_map_data.export.extrasolar import container, nebulae, population
from space_map_data.export.extrasolar.container import Written
from space_map_data.extrasolar.ids import cell_of
from space_map_data.extrasolar.nebulae import green
from space_map_data.extrasolar.nebulae import hash as hash_pn
from space_map_data.extrasolar.nebulae.shapes import format
from space_map_data.extrasolar.nebulae.shapes.sources import Geometry, Work, work
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.store import region_file
from space_map_data.extrasolar.tables import EXTENDED, FREW_2016
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)

SECTION = "shapes"
SHAPE_PATH = "shapes/{file}.gz"
FIELDS = (
    pa.field("shape_file", pa.string()),
    pa.field("shape_kind", pa.string()),
    pa.field("shape_reference", pa.string()),
    nebulae.PARTS,
    nebulae.CITATIONS,
    nebulae.FAMILY_MASKS,
)
# The Extended columns that FIELDS read, with the Metadata class and parent.
READ_COLUMNS = ["id", *nebulae.CITED_COLUMNS, "morphology"]
ZERO_TOKEN = "0" * container.TOKEN_SIZE
HALPHA_ASSUMES = (
    "H-alpha follows the H-beta geometry; its total is our flux S0 π θ² from Frew "
    "et al. 2016's surface brightness S0 and axes θ, where their eq. 2 has 4π θ²; "
    "π θ² is our check against HASH and Acker fluxes"
)
# A_V per E(B-V) of the R_V = 3.1 law, for the colour excess of a nebula's own
# light, which its source corrects with that law. A_V stands for A0 at 550 nm.
R_V = 3.1
_URL = re.compile(r"https?://\S+")

type Fitted = tuple[Geometry, dict[str, Any], list[tuple[str, format.Shape]]]


@dataclass
class Result:
    files: list[Written]
    # The section of metadata.json, without its distribution.
    entry: dict
    credits: list[dict]
    # The `kind` of each written shape's manifest source.
    sources: dict[str, str]
    counts: Counter
    # The nebulae of each family, in `nebulae.FAMILIES` order.
    family_counts: np.ndarray


def _ids(registry: Registry, identities: list[dict]) -> list[int]:
    """The Extended ID of each identity, 0 for none: by HASH id, else Green
    name, each catalogue in one lookup."""
    found = [0] * len(identities)
    for source, key in ((hash_pn.SOURCE, "hash"), (green.SOURCE, "green")):
        wanted = [
            (at, str(i[key]["id"] if key == "hash" else i[key]))
            for at, i in enumerate(identities)
            if i.get(key) and not found[at]
        ]
        if not wanted:
            continue
        ids = registry.lookup(source.catalogue, source.release, [w for _, w in wanted])
        for (at, _), id_ in zip(wanted, ids.tolist(), strict=True):
            found[at] = id_
    return found


def _row(registry: Registry, id_: int) -> tuple[float, float, float]:
    """The adopted distance, Frew's E(B-V) and our H-alpha flux from Frew's
    values (`nebulae.frew_halpha`) of an Extended row, NaN for none."""
    columns = ["adopted_distance", "halpha_surface_ebv"]
    rows = registry.read_table(
        EXTENDED.slug,
        int(region_of(cell_of(id_))),
        ["id", *columns, *nebulae.FREW_HALPHA],
    )
    at = np.flatnonzero(rows["id"].to_numpy() == id_) if rows is not None else []
    if not len(at):
        return np.nan, np.nan, np.nan
    distance, ebv = (float(floats(rows, c)[at[0]]) for c in columns)
    return distance, ebv, float(nebulae.frew_halpha(rows)[at[0]])


def _frew() -> Work:
    """The work of Frew et al. 2016, Table A4."""
    (entry,) = (c for c in load_catalogues("nebulae") if c.key == FREW_2016)
    return {
        "short": authors_year(entry.reference),
        "citation": f"{entry.reference}, Table A4",
        "url": entry.terms_url,
    }


def a0_of(stated: dict) -> float:
    """A0 at 550 nm (mag) of an extinction as a source states it."""
    if "ebv" in stated:
        return stated["ebv"] * stated.get("r_v", R_V)
    if "c_hbeta" in stated:
        return 2.5 * stated["c_hbeta"] / lines.K_LINE["hbeta"]
    return stated["a_v"]


def dereddened(shape: format.Shape, stated: dict | None) -> format.Shape:
    """`shape` with its totals free of the `stated` extinction (module
    docstring); unchanged with none."""
    if stated is None:
        return shape
    a0 = a0_of(stated)
    bands = []
    for band in shape.bands:
        total = band["total"]
        if total is not None:
            k = np.mean([lines.K_LINE[line] for line in band["lines"]])
            total = {
                **total,
                "flux_cgs": total["flux_cgs"] * 10 ** (0.4 * k * a0),
                "observed": False,
                "extinction_mag": round(float(k * a0), 3),
            }
        bands.append({**band, "total": total})
    header = {**shape.header, "extinction": {**stated, "a0": round(a0, 3)}}
    return format.Shape(header, shape.centres, shape.covariances, shape.shares, bands)


def with_halpha(shape: format.Shape, flux_cgs: float, frew: Work) -> format.Shape:
    """`shape` with an H-alpha band of `flux_cgs` from the work `frew` (module
    docstring); unchanged where it has no H-beta band, has an H-alpha band, or the
    flux is NaN."""
    found = [k for k, band in enumerate(shape.bands) if band["lines"] == ["hbeta"]]
    has_halpha = any("halpha" in band["lines"] for band in shape.bands)
    if not found or has_halpha or not np.isfinite(flux_cgs):
        return shape
    hbeta = found[0]
    band = {
        "id": "halpha",
        "lines": ["halpha"],
        "follows": shape.bands[hbeta]["id"],
        "total": {
            "flux_cgs": flux_cgs,
            "observed": False,
            "citation": f"our S0 π θ² from the surface brightness S0 and the axes "
            f"in {frew['citation']}",
            "works": [frew],
            "source": FREW_2016,
        },
    }
    header = {**shape.header, "assumes": [*shape.header["assumes"], HALPHA_ASSUMES]}
    if "regions" in header:
        header["regions"] = [
            {**region, "share": [*region["share"], region["share"][hbeta]]}
            for region in header["regions"]
        ]
    shares = np.concatenate([shape.shares, shape.shares[:, hbeta : hbeta + 1]], axis=1)
    return format.Shape(
        header, shape.centres, shape.covariances, shares, [*shape.bands, band]
    )


def scaled(shape: format.Shape, distance_pc: float, id_: int) -> format.Shape:
    """`shape` at `distance_pc` (module docstring)."""
    header = shape.header
    ratio = distance_pc / header["reference_distance_pc"]
    scale = np.array(
        [ratio, ratio, ratio if header["depth_scales_with_distance"] else 1.0]
    )
    return format.Shape(
        {
            **header,
            "id": id_,
            "reference_distance_pc": distance_pc,
            "scaled_from_pc": header["reference_distance_pc"],
        },
        shape.centres * scale,
        shape.covariances * scale[:, None] * scale[None, :],
        shape.shares,
        shape.bands,
    )


def authors_year(citation: str) -> str:
    """The authors and year that open a citation: a credit's organisation, so
    a client tells it for a paper."""
    return work(citation)["short"]


def _what(names: list[str]) -> str:
    return (
        f"3D shape of {names[0]}"
        if len(names) == 1
        else f"3D shapes of {len(names)} nebulae"
    )


def credit(header: dict, names: list[str]) -> dict:
    """The credit of a shape source, from the header of one of its shapes and
    the name of each nebula it gives a shape."""
    cited = work(header["source"])
    link = _URL.search(header.get("data") or "")
    url = link[0] if link else cited["url"]
    if url is None:
        raise ValueError(f"{header['key']}: no link to its source in {cited!r}")
    entry = {
        "name": f"{_what(names)} ({header['kind']})",
        "kind": CATALOGUE,
        "organisation": cited["short"],
        "source": url,
        "citation": cited["citation"],
    }
    if header["licence"]["id"]:
        entry["license"] = header["licence"]["id"]
    return entry


def _works(shape: format.Shape) -> list[dict]:
    """The works behind the totals and the stated extinction of `shape`."""
    stated = shape.header["extinction"]
    totals = [band["total"] for band in shape.bands if band["total"]]
    return [w for value in (*totals, stated) if value for w in value["works"]]


def work_credits(
    works: dict[str, tuple[dict, list[str]]], credited: Collection[str | None]
) -> list[dict]:
    """A credit for each work with a link, by url, with the names of the nebulae
    whose light it gives; none for a url in `credited`."""
    return [
        {
            "name": f"Light of the {_what(names)}",
            "kind": PAPER,
            "organisation": cited["short"],
            "source": url,
            "citation": cited["citation"],
        }
        for url, (cited, names) in works.items()
        if url not in credited
    ]


def build(
    registry: Registry, out: Path, scratch: Path, fitted: Iterable[Fitted]
) -> Result:
    """Write the shape files below `out`, and FIELDS of every Extended row to
    `scratch`, one file per region."""
    shapes = list(fitted)
    ids = _ids(registry, [entry["identity"] for _, entry, _ in shapes])
    counts: Counter = Counter()
    named: list[tuple[str, format.Shape]] = []
    pointers: dict[int, tuple[str, str, str]] = {}
    sources: dict[str, str] = {}
    by_source: dict[str, tuple[dict, list[str]]] = {}
    by_work: dict[str, tuple[dict, list[str]]] = {}
    frew = _frew()
    for (_, entry, files), id_ in zip(shapes, ids, strict=True):
        distance, ebv, halpha = _row(registry, id_) if id_ else (np.nan,) * 3
        reason = None
        if not id_:
            reason = "no Extended row"
        elif id_ in pointers:
            reason = "a second shape of its nebula"
        elif not np.isfinite(distance):
            reason = "no adopted distance"
        if reason:
            logger.warning("shape %s: %s, left out", entry["key"], reason)
            counts[f"shape left out: {reason}"] += 1
            continue
        header = files[0][1].header
        stated = header["extinction"] or (
            # Float32 in the table.
            {"ebv": round(ebv, 3), "citation": frew["citation"], "works": [frew]}
            if np.isfinite(ebv)
            else None
        )
        counts[f"shape totals: {'intrinsic' if stated else 'observed'}"] += 1
        lit = [
            (name, with_halpha(dereddened(shape, stated), halpha, frew))
            for name, shape in files
        ]
        if len(lit[0][1].bands) > len(files[0][1].bands):
            counts["shape H-alpha from Frew"] += 1
        named += [(name, scaled(shape, distance, id_)) for name, shape in lit]
        pointers[id_] = (files[0][0], header["kind"], header["source"])
        sources[entry["source"]] = header["kind"]
        name = entry["identity"]["names"][0]
        by_source.setdefault(entry["source"], (header, []))[1].append(name)
        for cited in _works(lit[0][1]):
            if cited["url"]:
                names = by_work.setdefault(cited["url"], (cited, []))[1]
                if name not in names:
                    names.append(name)
        counts["shapes"] += 1
        counts["shape files"] += len(files)
    credits = [credit(header, names) for header, names in by_source.values()]
    credited = {c["source"] for c in credits} | {frew["url"]}
    credits += work_credits(by_work, credited)
    token, files_written = _write(out, named)
    unresolved: Counter = Counter()
    family_counts = np.zeros(len(nebulae.FAMILIES), np.int64)
    # Held for every region: a part's whole can be in another region.
    regions = {
        region: population.read(registry, region, EXTENDED, READ_COLUMNS)
        for region in registry.table_regions(EXTENDED.slug)
    }
    wholes = nebulae.parts(regions.values())
    for region, rows in regions.items():
        held = rows["id"].to_pylist()
        works, missing = nebulae.cited(rows)
        unresolved += missing
        masks = nebulae.family_masks(rows)
        family_counts += nebulae.family_counts(masks)
        values = [
            (*pointers.get(id_, (None, None, None)), wholes.get(id_), cited, mask)
            for id_, cited, mask in zip(held, works, masks.tolist(), strict=True)
        ]
        columns = {"id": pa.array(held, pa.int64())}
        for k, field in enumerate(FIELDS):
            columns[field.name] = pa.array([v[k] for v in values], field.type)
        path = region_file(scratch, region)
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(columns), path)
    for bibcode, count in unresolved.most_common():
        logger.warning("reference %s names no work (%d rows)", bibcode, count)
    entry = {
        "token": token,
        "path": SHAPE_PATH,
        "shapes": len(pointers),
        "files": len(files_written),
        "bytes": sum(f.size for f in files_written),
        "index": [{"id": id_, "file": file} for id_, (file, _, _) in pointers.items()],
        "lines": lines.line_table(),
        "sprite_lines": lines.RATIO,
    }
    return Result(files_written, entry, credits, sources, counts, family_counts)


def _write(
    out: Path, named: list[tuple[str, format.Shape]]
) -> tuple[str, list[Written]]:
    """Write `named` gzipped with the token of them all in each header."""
    for _, shape in named:
        shape.header["token"] = ZERO_TOKEN
    digests = [hashlib.sha256(format.encode(shape)).digest() for _, shape in named]
    paths = [SHAPE_PATH.format(file=name) for name, _ in named]
    token = container.token_of(
        [Written(p, d, 0, 0) for p, d in zip(paths, digests, strict=True)]
    )
    written = []
    for path, digest, (_, shape) in zip(paths, digests, named, strict=True):
        shape.header["token"] = token
        data = gzip.compress(format.encode(shape), compresslevel=9, mtime=0)
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append(Written(path, digest, shape.count, len(data)))
    return token, written
