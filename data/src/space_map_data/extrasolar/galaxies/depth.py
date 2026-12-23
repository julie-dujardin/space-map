"""Modelled depths of clusters and nebulae with only a host distance."""

from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from scipy.special import stdtrit

from space_map_data.extrasolar.galaxies import cosmology, distance, images, structure
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.extrasolar.ids import cell_of
from space_map_data.extrasolar.registry import ingest_name
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.sources.distances import GALAXY
from space_map_data.extrasolar.sources.magellanic import OLD, YOUNG, CloudHosts, uniform
from space_map_data.extrasolar.store import region_file
from space_map_data.extrasolar.tables import DEPTH_CREDITS, METADATA, REDSHIFT
from space_map_data.utils.arrays import floats, map_sorted
from space_map_data.utils.paths import TILES_DIR

DISC = "disc"
HALO = "halo"
ARCSEC = np.radians(1 / 3600)
CARD_ROOT = TILES_DIR / "v1" / images.IMAGE_TREE


def halo(ids: np.ndarray, rays: np.ndarray, sight: np.ndarray) -> np.ndarray:
    """Distance in host units. A spherical r⁻⁴ density gives z/R = t₃/√3."""
    projected = np.linalg.norm(np.cross(rays, sight), axis=1)
    return rays @ sight + projected * stdtrit(3, uniform(ids, 0x48414C4F)) / np.sqrt(3)


def _warped(rays: np.ndarray, rings: np.ndarray, near: int, limit: float) -> np.ndarray:
    """Intersect the sightlines with the card's tilted rings in host units."""
    east, north, away = rays.T
    radius, angle, tilt = rings.T
    transverse = np.hypot(east, north)

    def plane(r: np.ndarray) -> np.ndarray:
        pa_rad = np.radians(np.interp(r, radius, angle))
        minor = east * np.cos(pa_rad) - north * np.sin(pa_rad)
        return 1 / (
            away + near * minor * np.tan(np.radians(np.interp(r, radius, tilt)))
        )

    # The bake bounds the minor-axis growth to keep the sheet single valued.
    low = np.zeros(len(rays))
    high = np.full(len(rays), limit)
    for _ in range(40):
        mid = (low + high) / 2
        scale = plane(mid)
        inside = np.hypot(scale * transverse, scale * away - 1) <= mid * ARCSEC
        low = np.where(inside, low, mid)
        high = np.where(inside, mid, high)
    return plane(high)


def disc(row: pa.Table, rays: np.ndarray, card: dict | None) -> tuple[np.ndarray, dict]:
    """Distances in host units within the disc, NaN outside its rim."""
    missing = np.full(len(rays), np.nan)
    diameter = floats(row, "diameter")[0]
    if not diameter > 0:
        return missing, {}
    # Sky images provide no physical disc radius.
    limit = (
        min(card["half_arcsec"]) if card and card["frame"] == "disc" else diameter * 30
    )
    imaged = None
    if card and card["geometry_source"] == images.MEASURED:
        imaged = {k: np.array([card.get(k)], float) for k in images.SUMMARY_COLUMNS}
    ra, dec = floats(row, "ra"), floats(row, "dec")
    provenance: dict[str, np.ndarray] = {}
    shape, _ = structure.shape_rows(
        row, np.array([limit * ARCSEC]), np.zeros(1), imaged, provenance=provenance
    )
    if shape["type"][0] == structure.BROAD_TYPES.index("E") + 1:
        return missing, {}
    sight, north, east = (v[0] for v in structure.sky_axes(ra, dec))
    if card and card["frame"] == "sky":
        away = rays @ sight
        scale = np.divide(1.0, away, out=missing, where=away > 0)
        radius = np.linalg.norm(scale[:, None] * rays - sight, axis=1)
        return np.where(radius <= limit * ARCSEC, scale, np.nan), {}
    n = structure.from_octahedral(shape["normal_u"], shape["normal_v"])[0]
    # The client stores the decoded normal in three signed shorts.
    n = np.floor(n * 32767 + 0.5)
    sources = {}
    for key, (column,) in provenance.items():
        if column:
            sources[key] = (
                card["credit"] if card and column == "image" else row[column][0].as_py()
            )
    with np.errstate(divide="ignore", invalid="ignore"):
        if card and card["frame"] == "disc" and card.get("rings"):
            pa_rad = np.radians(card["position_angle"])
            near = -1 if n @ (np.cos(pa_rad) * east - np.sin(pa_rad) * north) > 0 else 1
            scale = _warped(
                rays @ np.stack([east, north, sight]).T,
                np.asarray(card["rings"]),
                near,
                limit,
            )
            sources["depth_rings"] = card["rings_credit"]["credit"]
        else:
            scale = (sight @ n) / (rays @ n)
        radius = np.linalg.norm(scale[:, None] * rays - sight, axis=1)
    return np.where((scale > 0) & (radius <= limit * ARCSEC), scale, np.nan), sources


def _selected(directory: Path, ids: np.ndarray, columns: list[str]):
    regions = region_of(cell_of(ids))
    for region in np.unique(regions):
        path = region_file(directory, int(region))
        if path.exists():
            rows = pq.read_table(path, columns=["id", *columns])
            yield rows.filter(pc.is_in(rows["id"], pa.array(ids[regions == region])))


def place(
    tables: Path,
    ingest: int,
    rows: pa.Table,
    host: np.ndarray,
    galaxy_ids: np.ndarray,
    galaxies: distance.Adopted,
    own: Candidate,
    clouds: CloudHosts,
) -> tuple[Candidate, Candidate, dict[str, pa.Array]]:
    """Replace only the host fallback. Excluded rows have host zero."""
    from space_map_data.extrasolar.clusters.rows import GLOBULAR

    # LVDB also reports inherited distances in the catalogue distance column.
    inherited = pc.is_in(
        rows["distance_method"], pa.array([distance.HOST, GALAXY])
    ).to_numpy(zero_copy_only=False)
    outside_clouds = clouds.codes(host) < 0
    host = np.where(np.isnan(own.distance) | inherited, host, 0)
    order = np.argsort(galaxy_ids)
    at = (
        map_sorted(galaxy_ids[order], order, host, -1)
        if order.size
        else np.full(len(rows), -1)
    )
    del order
    host = np.where(at >= 0, host, 0)
    ids = rows["id"].to_numpy()
    ra, dec = floats(rows, "ra"), floats(rows, "dec")
    clusters = "age" in rows.column_names
    kind = (
        clouds.cluster_population(host, floats(rows, "age"))
        if clusters
        else np.full(len(rows), YOUNG)
    )
    version = ingest_name(ingest)
    if not clusters:
        from space_map_data.extrasolar.nebulae.match import EVOLVED

        evolved = pa.array(sorted(EVOLVED), pa.string())
        for meta in _selected(
            tables / METADATA.slug / version,
            ids[(host > 0) & ~outside_clouds],
            ["class"],
        ):
            old = meta.filter(pc.is_in(meta["class"], value_set=evolved))
            kind[np.isin(ids, old["id"].to_numpy())] = OLD
    details: dict[str, pa.Array] = {}
    surface = clouds.candidate(host, ra, dec, kind, details)
    on = np.isfinite(surface.distance)

    def combine(model: np.ndarray, fallback: np.ndarray) -> np.ndarray:
        if not fallback.size:
            return model.copy()
        return np.where(
            on, model, np.where(at >= 0, fallback[np.maximum(at, 0)], np.nan)
        )

    values = combine(surface.distance, galaxies.distance)
    errors = combine(surface.error, galaxies.error)
    methods = np.where(on, surface.method, distance.HOST).astype(object)
    credits = {field.name: np.full(len(rows), None, object) for field in DEPTH_CREDITS}
    eligible = (host > 0) & outside_clouds & (values > 0) & np.isfinite(ra + dec)
    globular = np.zeros(len(rows), bool)
    if clusters:
        for meta in _selected(
            tables / METADATA.slug / version, ids[eligible], ["class"]
        ):
            found = meta.filter(pc.equal(meta["class"], GLOBULAR))
            globular |= np.isin(ids, found["id"].to_numpy())
    columns = [
        "ra",
        "dec",
        *structure.INPUT_COLUMNS,
        "kinematics_source",
        "moments_source",
        "disc_source",
        "near_side_source",
    ]
    for hosts in _selected(
        tables / REDSHIFT.slug / version, np.unique(host[eligible]), columns
    ):
        for i, key in enumerate(hosts["id"].to_pylist()):
            row = hosts.slice(i, 1)
            members = np.flatnonzero(eligible & (host == key))
            rays = cosmology.unit_vectors(ra[members], dec[members])
            sight = cosmology.unit_vectors(floats(row, "ra"), floats(row, "dec"))[0]
            gc = globular[members]
            if gc.any():
                scale = halo(ids[members[gc]], rays[gc], sight)
                keep = (scale > 0) & np.isfinite(scale)
                where = members[gc][keep]
                values[where] *= scale[keep]
                methods[where] = HALO
            if gc.all():
                continue
            path = CARD_ROOT / images.CARD_PATH.format(id=key)
            card = images.read_metadata(path.read_bytes()) if path.exists() else None
            scale, sources = disc(row, rays[~gc], card)
            keep = np.isfinite(scale)
            where = members[~gc][keep]
            values[where] *= scale[keep]
            methods[where] = DISC
            for name, source in sources.items():
                credits[name][where] = source
    # Keep the catalogue fallback outside the model footprint.
    modelled = on | (methods == DISC) | (methods == HALO)
    values[~modelled & np.isfinite(own.distance)] = np.nan
    own = own._replace(distance=np.where(modelled, np.nan, own.distance))
    return (
        own,
        Candidate(values, errors, pa.array(methods, pa.string())),
        details | {k: pa.array(v, pa.string()) for k, v in credits.items()},
    )
