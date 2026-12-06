"""Fit every shape (`fitted`), and the CLI build of its files, manifest and checks.

`fitted` gives each shape's manifest entry and its files in memory. The export
(`export/extrasolar/shapes.py`) scales and writes them. The CLI build writes, in
the given directory:
- `<key>.nebs`, or for a split shape `<key>.nebs` (coarse) and `<key>.<region>.nebs`.
- `manifest.json`: for each shape its files, source and catalogue identity (HASH id
  and PN G, Green name, common names).
- `report.json` and `<key>.png`: Gaussian count, bytes, band totals, and the source
  and the fit seen from Earth (east left, north up) and from the side.

A build first removes the files of the build that the old manifest lists.
"""

import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from space_map_data.extrasolar.nebulae.shapes import check, format, sources
from space_map_data.extrasolar.nebulae.shapes.fit import fit_gaussians

logger = logging.getLogger(__name__)

# Gaussians of all the detail files of a split shape.
DETAIL_BUDGET = 48_000


def _octant(points: np.ndarray) -> np.ndarray:
    """Region 0-7 of each point: bit 0 east, bit 1 north, bit 2 away."""
    return (points > 0).astype(np.int64) @ np.array((1, 2, 4))


def _shape(
    geometry: sources.Geometry, fitted: tuple, role: dict[str, Any]
) -> format.Shape:
    centres, covs, shares = fitted
    header = dict(geometry.header, key=geometry.key, **role)
    return format.Shape(header, centres, covs, shares, geometry.bands)


def _by_region(
    fitted: tuple[np.ndarray, np.ndarray, np.ndarray],
) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray], np.ndarray]:
    """`fitted` with its Gaussians in one run per region of their centres, and the
    region of each."""
    centres, covs, shares = fitted
    region = _octant(centres)
    order = np.argsort(region, kind="stable")
    return (centres[order], covs[order], shares[order]), region[order]


def _split(geometry: sources.Geometry) -> list[tuple[str, format.Shape]]:
    """A coarse file with its Gaussians in one run per region of their centres, and
    per region a detail file of the detail Gaussians centred in it.

    A fit of part of the samples underfills its cut faces, and a fit of a region with
    a margin counts the margin's light twice, so both layers are fitted whole and
    split by centre. A scale to the coarse run's light would step the light at the
    faces, so a detail file keeps its own; the two differ by a few percent.
    """
    args = (geometry.points, geometry.weights, geometry.cell)
    coarse, of = _by_region(fit_gaussians(*args, geometry.budget, geometry.smooth))
    detail, detail_of = _by_region(fit_gaussians(*args, DETAIL_BUDGET, geometry.smooth))
    regions = []
    files: list[tuple[str, format.Shape]] = []
    for r in np.unique(of).tolist():
        run = np.flatnonzero(of == r)
        part = tuple(values[detail_of == r] for values in detail)
        name = f"{geometry.key}.{r}.nebs"
        files.append((name, _shape(geometry, part, {"role": "detail", "region": r})))
        regions.append(
            {
                "region": r,
                "file": name,
                "coarse": [int(run[0]), len(run)],
                "share": part[2].sum(axis=0).tolist(),
            }
        )
    role = {"role": "coarse", "regions": regions}
    return [(f"{geometry.key}.nebs", _shape(geometry, coarse, role)), *files]


def _check(geometry: sources.Geometry, files: list[Path], out: Path) -> dict[str, Any]:
    shapes = [format.decode(f.read_bytes()) for f in files]
    whole = shapes[0]
    band_sums = whole.shares.sum(axis=0).astype(float)
    # Each band's part of the source's light, so the images show the summed light.
    band_light = geometry.weights.sum(axis=0) / geometry.weights.sum()
    totals = []
    for k, band in enumerate(whole.bands):
        total = band["total"]
        fitted = None if total is None else band_sums[k] * total["flux_cgs"]
        cited = None if total is None else total["flux_cgs"]
        totals.append({"band": band["id"], "cited": cited, "fitted": fitted})
    half = float(np.percentile(np.abs(geometry.points), 99.9)) * 1.15
    sky = (0, 1)
    source = check.sample_image(
        geometry.points, geometry.weights.sum(axis=1), geometry.cell, half, sky
    )
    light = whole.shares @ band_light
    fit = check.gaussian_image(whole.centres, whole.covariances, light, half, sky)
    side = check.gaussian_image(whole.centres, whole.covariances, light, half, (2, 1))
    panels = [
        (f"{geometry.key} source, from Earth", source[:, ::-1]),
        (f"{whole.count} Gaussians, from Earth", fit[:, ::-1]),
        ("Gaussians, side (away to the right)", side),
    ]
    if len(whole.bands) > 1:
        for k, band in enumerate(whole.bands):
            image = check.gaussian_image(
                whole.centres, whole.covariances, whole.shares[:, k], half, sky
            )
            panels.append((f"{band['id']} only, from Earth", image[:, ::-1]))
    report = {
        "key": geometry.key,
        "files": [
            {"file": f.name, "bytes": f.stat().st_size, "gaussians": s.count}
            for f, s in zip(files, shapes, strict=True)
        ],
        "share_sums": band_sums.tolist(),
        "totals": totals,
        "half_width_pc": half,
        "similarity_from_earth": check.similarity(source, fit),
    }
    if len(shapes) > 1:
        details = shapes[1:]
        centres = np.concatenate([s.centres for s in details])
        covs = np.concatenate([s.covariances for s in details])
        shares = np.concatenate([s.shares for s in details])
        detail = check.gaussian_image(centres, covs, shares @ band_light, half, sky)
        panels.insert(2, (f"{len(shares)} detail Gaussians", detail[:, ::-1]))
        report["detail_share_sums"] = shares.sum(axis=0).astype(float).tolist()
        report["similarity_detail_from_earth"] = check.similarity(source, detail)
    check.save_panels(out / f"{geometry.key}.png", panels)
    return report


def _squash(name: str) -> str:
    return re.sub(r"\s+", "", name).lower()


def _identity(
    identity: dict[str, Any], hash_rows: list, green: set[str]
) -> dict[str, Any]:
    """The catalogue identity with the HASH row found by PN G, else by name."""
    found = dict(identity)
    if "png" in identity:
        names = {_squash(n) for n in identity["names"]}
        row = next((r for r in hash_rows if r[1] == identity["png"]), None)
        if row is not None and _squash(row[2]) not in names:
            logger.warning(
                "%s: HASH %d has PN G %s under the name %s",
                identity["names"],
                row[0],
                row[1],
                row[2],
            )
        if row is None:
            row = next((r for r in hash_rows if _squash(r[2]) in names), None)
        if row is None:
            logger.warning("%s: no HASH row by PN G or name", identity["names"])
        found["hash"] = (
            None if row is None else {"id": row[0], "png": row[1], "name": row[2]}
        )
    if "green" in identity and identity["green"] not in green:
        raise ValueError(f"{identity['green']} is not in Green's catalogue")
    return found


def _clear(out: Path) -> None:
    """Remove the files that the previous build wrote to `out`. Refuse other files."""
    manifest = out / "manifest.json"
    if not manifest.exists():
        if any(out.iterdir()):
            raise ValueError(f"{out} has files but no manifest of a shape build")
        return
    shapes = json.loads(manifest.read_text())["shapes"]
    names = [n for s in shapes for n in (*s["files"], f"{s['key']}.png")]
    for name in (*names, "report.json", "manifest.json"):
        (out / name).unlink(missing_ok=True)


def fitted(
    only: list[str] | None = None, catalogued: bool = False
) -> Iterator[tuple[sources.Geometry, dict[str, Any], list[tuple[str, format.Shape]]]]:
    """Each shape of the sources `only` (all when None): its geometry, its manifest
    entry and its files, the whole or coarse file first. `catalogued` leaves out,
    before the fit, a shape whose identity names no PN G designation or Green name,
    the keys by which the export finds its nebula."""
    hash_rows, green = sources.hash_rows(), sources.green_names()
    for source, reader in sources.READERS.items():
        if only and source not in only:
            continue
        for geometry in reader():
            if catalogued and not {"png", "green"} & geometry.identity.keys():
                logger.warning("%s: no catalogue identity, not fitted", geometry.key)
                continue
            logger.info("%s: %d samples", geometry.key, len(geometry.points))
            if geometry.regions:
                files = _split(geometry)
            else:
                fit = fit_gaussians(
                    geometry.points,
                    geometry.weights,
                    geometry.cell,
                    geometry.budget,
                    geometry.smooth,
                )
                files = [
                    (f"{geometry.key}.nebs", _shape(geometry, fit, {"role": "whole"}))
                ]
            entry = {
                "key": geometry.key,
                "source": source,
                "files": [name for name, _ in files],
                "identity": _identity(geometry.identity, hash_rows, green),
                "lighting": geometry.header["lighting"],
                "bands": geometry.bands,
            }
            yield geometry, entry, files


def build(out: Path, only: list[str] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    _clear(out)
    manifest, report = [], []
    for geometry, entry, files in fitted(only):
        paths = []
        for name, shape in files:
            format.write(out / name, shape)
            paths.append(out / name)
        report.append(_check(geometry, paths, out))
        manifest.append(entry)
        logger.info("%s: %s", geometry.key, report[-1]["files"])
    (out / "manifest.json").write_text(
        json.dumps({"version": format.VERSION, "shapes": manifest}, indent=1)
    )
    (out / "report.json").write_text(json.dumps(report, indent=1))
