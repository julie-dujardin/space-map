"""The star ingest: Gaia, Hipparcos, SIMBAD, the IAU star names, the
exoplanet catalogues with their planets, the distance catalogues, the
literature table, the white-dwarf catalogues, the star systems, the galaxy
list, then Wikidata.

Gaia goes first, so a star that Gaia measured has its home and its cell from
Gaia. The Gaia pass reads the DR4 regions, then the weak DR4 rows of the
SIMBAD stars and the planet hosts that the regions lack. Its rows join the
catalogues by their DR3 id. GAIA_DR4 supersedes DR3: at the first ingest that runs it,
a DR3 ID that the DR4 pass does not reach retires, so that ingest needs
`max_retired`. A Hipparcos star takes its Gaia best neighbour, unless
SIMBAD gives that source to another star. A system's Hipparcos star with no
best neighbour takes the Gaia source of the primary that SIMBAD hands its
number to. Hipparcos is two passes: the new reduction, then the entries of
1997 that it drops. SIMBAD is two passes: its stars, then the HIP
numbers of its stars with a Gaia DR3 id. A HIP number whose Gaia best
neighbour SIMBAD gives to another star has no best neighbour. The distance
passes never mint, so they come after every pass that matches by position,
and so do the white-dwarf catalogues, whose rows claim their Gaia DR3 star.
The star systems come after them: they read the stars that the passes made,
and the stars of a system take its shared distance. The galaxy list mints its
galaxies in table 4, then the galaxy catalogues pass (`galaxies/ingest.py`).
A Gaia row at a galaxy centre is a nucleus, and no pass stages it. Wikidata
goes last: it is not permanent, so its claims settle on the joins of all the
other passes.

The pulsar catalogues (ATNF, McGill, GPPS) come after SIMBAD: a pulsar
joins the SIMBAD row or the Gaia star that it is, else it mints in the Pulsar
timing table (`pulsars.ingest`). The metallicity catalogues (PASTEL, APOGEE
DR17, the LAMOST DR10 M dwarfs), the class catalogues (GCVS, SPICY) and the
age catalogues are no pass. Their rows join the rows of a pass: the Gaia rows
by source_id, PASTEL and the GCVS also the Hipparcos rows by HIP number. Of
the age catalogues, APOKASC-3 and Xiang & Rix 2022 join the Gaia rows, and
HIP_AGE_CATALOGUES the Hipparcos rows.

`limit` reads only the first Gaia regions that hold that many stars.
`regions` reads only the Gaia regions that touch these sky regions. Both read the
Hipparcos stars, names and pulsars in the same pixels. The galaxy and
star-cluster catalogues are no part of a pixel, so they are read whole. Such an
ingest is partial: it retires nothing, but it rebuilds the tables from what it
read. It never goes to REGISTRY_ROOT, because every later ingest keeps the IDs
that it mints.
"""

import logging
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.download.providers.stars import (
    gaia_dr3,
    gaia_source,
    wikidata_stars,
)
from space_map_data.extrasolar import placement, sky
from space_map_data.extrasolar.engine import IngestResult, IngestRun, Source
from space_map_data.extrasolar.exoplanets import ingest as exoplanets
from space_map_data.extrasolar.exoplanets import wikidata as planet_wikidata
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.pulsars.binaries import binary_pulsars
from space_map_data.extrasolar.pulsars.ingest import (
    Catalogues,
    add_pulsars,
    place_parents,
)
from space_map_data.extrasolar.registry import Registry, RegistryError
from space_map_data.extrasolar.sources import (
    apogee,
    apokasc,
    casagrande,
    david_hillenbrand,
    distances,
    gaia,
    galaxies,
    gcvs,
    hipparcos,
    jmdc,
    lamost,
    literature,
    magellanic,
    mamajek_hillenbrand,
    names,
    pastel,
    simbad,
    spicy,
    stock,
    white_dwarfs,
    wikidata,
    xiang_rix,
    xray_binaries,
)
from space_map_data.extrasolar.sources.gaia import (
    DR3_SOURCE_DIR,
    GAIA_DR4,
    BestNeighbours,
    GaiaReader,
    Regions,
    SourceTable,
    check_downloads,
    in_ranges,
    region_range,
)
from space_map_data.extrasolar.sources.hipparcos import HIPPARCOS, HIPPARCOS_1997
from space_map_data.extrasolar.sources.names import IAU_WGSN
from space_map_data.extrasolar.sources.simbad import SIMBAD, SIMBAD_HIP
from space_map_data.extrasolar.sources.wikidata import WIKIDATA
from space_map_data.extrasolar.systems.ingest import (
    add_systems,
    check_inputs,
    read_inputs,
)
from space_map_data.extrasolar.systems.pairs import SYSTEM_ORBIT_COLUMNS
from space_map_data.extrasolar.tables import (
    BINARY_ORBIT,
    METADATA,
    POINT_SOURCE,
    REDSHIFT,
    SYSTEM,
    WHITE_DWARF_FIT,
)
from space_map_data.utils.paths import REGISTRY_BACKUP_DIR, REGISTRY_ROOT

logger = logging.getLogger(__name__)

# Threads that read the Gaia chunks while the engine stages them.
READ_WORKERS = 8
# The age catalogues of bright stars, which name their stars by HIP number.
HIP_AGE_CATALOGUES = (david_hillenbrand, mamajek_hillenbrand, stock, casagrande)
MAGNITUDE_BINS = (2, 4, 6, 8, 10)


def _keep(table: pa.Table, ranges: list[tuple[int, int]] | None) -> pa.Table:
    if ranges is None:
        return table
    ra = table["match_ra"].to_numpy(zero_copy_only=False)
    dec = table["match_dec"].to_numpy(zero_copy_only=False)
    return table.filter(pa.array(in_ranges(ra, dec, ranges)))


def in_sky_regions(files: dict[str, Path], regions: Collection[int]) -> dict[str, Path]:
    """The Gaia DR4 region files that hold a pixel of one of the sky `regions`."""
    outside = sorted(set(regions) - set(range(sky.REGION_COUNT)))
    if outside:
        raise ValueError(f"no such sky regions: {outside}")
    shift = 2 * (gaia_source.PIXEL_LEVEL - sky.REGION_LEVEL)
    wanted = [(r << shift, (r + 1) << shift) for r in regions]
    return {
        name: path
        for name, path in files.items()
        if any(
            region_range(name)[0] < last and first < region_range(name)[1]
            for first, last in wanted
        )
    }


def _hip_best(best: BestNeighbours) -> dict[str, str]:
    return {str(hip): str(gaia) for hip, gaia in best.source_of().items()}


def _dr3_chunks(regions: list[str] | None) -> list[Path]:
    """The gaia_dr3_source chunks, or those that overlap `regions`."""
    paths = sorted(DR3_SOURCE_DIR.glob(f"{gaia_dr3.CHUNK_PREFIX}*.parquet"))
    if regions is None:
        return paths
    wanted = Regions.of(regions).dr3_ranges(regions)
    return [
        path
        for path in paths
        if any(
            low <= gaia_dr3.pixel_range(path.name)[1]
            and gaia_dr3.pixel_range(path.name)[0] <= high
            for low, high in wanted
        )
    ]


def ingest(
    root: Path = REGISTRY_ROOT,
    backup_root: Path = REGISTRY_BACKUP_DIR,
    limit: int | None = None,
    workers: int = READ_WORKERS,
    exoplanet_inputs: exoplanets.Inputs = exoplanets.DEFAULT_INPUTS,
    max_retired: int | None = None,
    regions: Collection[int] | None = None,
    max_deleted: int | None = None,
) -> tuple[IngestResult, str]:
    """Run the star ingest; returns its result and a summary of the stars.

    `max_retired` overrides the cap of IDs that the ingest may retire, and
    `max_deleted` that of the older links it may delete.
    """
    partial = limit is not None or regions is not None
    if partial:
        if root.resolve() == REGISTRY_ROOT.resolve():
            raise RegistryError(
                f"a partial ingest never goes to the default registry {root}:"
                " use another root"
            )
        if any(e["complete"] for e in Registry(root).ingests):
            raise RegistryError(
                f"{root} holds a complete ingest, and a partial one would rebuild"
                " its tables from part of the input: use another root"
            )
    check_inputs()
    # Read before the Gaia passes, so a missing input fails in seconds.
    pulsar_catalogues = Catalogues.read()
    xray_binaries.check_inputs()
    white_dwarfs.check_inputs()
    # A partial ingest retires nothing, so it may read part of a download.
    if not partial:
        check_downloads()
        magellanic.check_downloads()
    simbad_list = simbad.SimbadList.read()
    handed = simbad_list.handed()
    best = BestNeighbours.read()
    best = best.without(simbad.disputed_hip(simbad_list, handed, _hip_best(best)))
    best = best.with_pairs(
        simbad.handed_neighbours(simbad_list, handed, _hip_best(best))
    )
    reader = GaiaReader(
        best,
        workers=workers,
        orbit_columns=SYSTEM_ORBIT_COLUMNS,
        members=magellanic.Members.read(),
    )
    gaia_regions = reader.regions(limit)
    if regions is not None:
        gaia_regions = in_sky_regions(gaia_regions, regions)
    ranges = [region_range(r) for r in gaia_regions] if partial else None
    hip_stars = hipparcos.read_stars()
    # PASTEL needs astrometry. The 1997 entries that hip2 drops have none.
    astrometric = hip_stars.filter(pc.is_valid(hip_stars["ra_rad"]))
    # PASTEL finds its Gaia stars among the DR3 positionable stars.
    dr3_chunks = _dr3_chunks(list(gaia_regions) if partial else None)
    pastel_stars = pastel.read_stars(dr3_chunks, astrometric, best, workers)
    by_gaia = pc.greater(pastel_stars["source_id"], 0)
    reader = replace(
        reader,
        joined=(
            SourceTable.of(pastel_stars.filter(by_gaia), pastel.COLUMNS),
            SourceTable.of(apogee.read_stars(), apogee.COLUMNS),
            SourceTable.of(lamost.read_stars(), lamost.COLUMNS),
            SourceTable.of(apokasc.read_stars(), apokasc.COLUMNS),
            SourceTable.of(
                xiang_rix.read_stars(dr3_chunks, workers), xiang_rix.COLUMNS
            ),
        ),
    )
    stars, rough = hipparcos.engine_rows(
        hip_stars, best, pastel_stars.filter(pc.invert(by_gaia))
    )
    for ages in HIP_AGE_CATALOGUES:
        found = ages.read_stars()
        stars = hipparcos.join_by_hip(stars, found, ages.COLUMNS)
        rough = hipparcos.join_by_hip(rough, found, ages.COLUMNS)
    hip_names = {
        int(hip): name
        for rows in (stars, rough)
        for hip, name in zip(rows["catalogue_id"].to_pylist(), rows["name"].to_pylist())
    }
    positions = {
        hip: (ra, dec)
        for rows in (stars, rough)
        for hip, ra, dec in zip(
            rows["catalogue_id"].to_pylist(),
            rows["match_ra"].to_pylist(),
            rows["match_dec"].to_pylist(),
        )
    }
    hipparcos_hd = {str(hd) for hd in hip_stars["hd"].drop_null().to_pylist()}
    simbad_list.hold(
        {
            hip: mag
            for rows in (stars, rough)
            for hip, mag in zip(
                rows["catalogue_id"].to_pylist(), rows["match_mag"].to_pylist()
            )
            if mag is not None
        }
    )
    # `hold` takes rows away, which changes what the systems hand down.
    handed = simbad_list.handed()
    # A GCVS star takes the ids of its SIMBAD row, which `hold` can change.
    gcvs_stars = gcvs.read_stars(simbad_list, handed, best.source_of())
    gcvs_by_gaia = pc.greater(gcvs_stars["source_id"], 0)
    reader = replace(
        reader,
        joined=(
            *reader.joined,
            SourceTable.of(gcvs_stars.filter(gcvs_by_gaia), gcvs.COLUMNS),
            SourceTable.of(spicy.read_stars(), spicy.COLUMNS),
        ),
    )
    gcvs_by_hip = gcvs_stars.filter(pc.invert(gcvs_by_gaia))
    stars = hipparcos.join_by_hip(stars, gcvs_by_hip, gcvs.COLUMNS)
    rough = hipparcos.join_by_hip(rough, gcvs_by_hip, gcvs.COLUMNS)
    simbad_rows, simbad_hip_rows = simbad.engine_rows(
        simbad_list, handed, hipparcos_hd, _hip_best(best), positions
    )
    simbad_positions = {
        oid: (ra, dec)
        for oid, ra, dec in zip(
            simbad_rows["catalogue_id"].to_pylist(),
            simbad_rows["match_ra"].to_pylist(),
            simbad_rows["match_dec"].to_pylist(),
        )
    }
    iau_rows = simbad.iau_rows(simbad_list, handed, simbad_rows)
    name_rows = names.engine_rows(positions, simbad=iau_rows)
    hd_positions = {**wikidata.hd_positions(stars), **wikidata.hd_positions(rough)}
    items = wikidata_stars.read_items()
    item_rows = wikidata.engine_rows(items, positions, hd_positions)
    stars, rough = _keep(stars, ranges), _keep(rough, ranges)
    simbad_rows, name_rows = _keep(simbad_rows, ranges), _keep(name_rows, ranges)
    simbad_hip_rows = _keep(simbad_hip_rows, ranges)
    item_rows = _keep(item_rows, ranges)
    host_dr4, reader.named_parameters = exoplanets.read_host_dr4(exoplanet_inputs)
    reader.named_dr4 = gaia.weak_rows(gaia.read_named_dr4(), host_dr4)
    # A partial ingest expects only the names in its pixels.
    name_ids = (
        names.read_names() if ranges is None else name_rows["catalogue_id"].to_pylist()
    )
    if ranges is not None:
        logger.info(
            "partial ingest: %d Gaia regions, %d Hipparcos stars, %d names,"
            " %d Wikidata items",
            len(gaia_regions),
            stars.num_rows + rough.num_rows,
            name_rows.num_rows,
            item_rows.num_rows,
        )
    complete = not partial
    galaxy_inputs = galaxy_ingest.prepare()
    with IngestRun.start(root, backup_root) as run:
        run.events.append(simbad_list.events)
        run.add(
            GAIA_DR4, galaxy_inputs.nuclei.drop(reader.batches(gaia_regions)), complete
        )
        read = exoplanets.read(reader, exoplanet_inputs)
        # The weak DR4 rows that no positionable DR4 row claims, by DR3 id.
        named = gaia.unclaimed(reader)
        stored = distances.StoredGaia(
            named["source_id"].to_numpy(),
            np.unique(distances.dr3_claims(simbad_rows)),
            reader.positioned,
            reader.flagged,
            reader.weakly_claimed,
        )
        distance_rows: list[tuple[Source, Iterable[pa.Table]]] = [
            (source, [_keep(rows, ranges)])
            for source, rows in (
                (distances.REYLE_2021, distances.reyle_rows(stored)),
                (distances.ULTRACOOLSHEET, distances.ultracool_rows(stored)),
                (distances.HUNT_REFFERT_2024, distances.cluster_rows(stored)),
                (
                    literature.LITERATURE,
                    literature.engine_rows(
                        positions,
                        hd_positions,
                        simbad_positions,
                        measured=literature.measured_tables(),
                    ),
                ),
                (
                    distances.SIMBAD_PARALLAX,
                    distances.simbad_parallax_rows(simbad_list, named),
                ),
            )
        ]
        distance_rows.append(
            (
                distances.MAGELLANIC_CLOUDS,
                (
                    _keep(magellanic.engine_rows(pa.table(batch)), ranges)
                    for placed in reader.placed or []
                    for batch in placed.to_batches(magellanic.BATCH_ROWS)
                ),
            )
        )
        run.add(HIPPARCOS, [stars], complete)
        run.add(HIPPARCOS_1997, [rough], complete)
        run.add(SIMBAD, [simbad_rows], complete)
        run.add(SIMBAD_HIP, [simbad_hip_rows], complete)
        pulsars = add_pulsars(run, simbad_list, pulsar_catalogues, ranges)
        run.add(IAU_WGSN, [name_rows], complete)
        # The hosts without ids look for twins among the stars of these passes.
        planets = exoplanets.prepare(
            read,
            run,
            hip_names,
            exoplanet_inputs,
            names.claimed(name_rows, iau_rows),
            set(simbad_rows["catalogue_id"].to_pylist()),
        )
        planets.host_rows = {
            name: _keep(rows, ranges) for name, rows in planets.host_rows.items()
        }
        exoplanets.add_passes(run, planets, complete)
        for source, batches in distance_rows:
            run.add(source, batches, complete)
        for source, rows in white_dwarfs.engine_rows(stored):
            run.add(source, [_keep(rows, ranges)], complete)
        # After every pass that the systems read, so that a counterpart is a
        # star that they keep.
        binaries = xray_binaries.read_xray_binaries()
        if ranges is not None:
            inside = in_ranges(
                np.array([item.ra for item in binaries.rows]),
                np.array([item.dec for item in binaries.rows]),
                ranges,
            )
            binaries.rows = [item for item, i in zip(binaries.rows, inside) if i]
        binaries = xray_binaries.gaia_counterparts(run, binaries)
        # A counterpart is a star of the run, which a partial ingest keeps
        # only in its ranges.
        staged = set(simbad_rows["catalogue_id"].to_pylist())
        staged_positions = {
            oid: at for oid, at in simbad_positions.items() if oid in staged
        }
        binaries = xray_binaries.simbad_counterparts(
            binaries,
            simbad_list,
            staged_positions,
            lambda ids: reader.positioned(ids) & ~reader.flagged(ids),
        )
        binaries = xray_binaries.cluster_counterparts(run, binaries, staged_positions)
        # The systems read the rows of the passes so far, and the catalogue
        # distances of `binaries`, whose passes come after them.
        inputs, index = read_inputs(
            run,
            simbad_list,
            planets,
            read.hub,
            reader,
            binaries,
            binary_pulsars(pulsars, binaries.rows),
        )
        found = add_systems(run, inputs, index, complete)
        # After the systems: the donor takes the name of its point without
        # the binary's, and the class of a binary reads the points that hold
        # their pair.
        drawn = found.plan.drawn
        held = drawn.xray_points if drawn is not None else frozenset()
        for source in xray_binaries.SOURCES.values():
            rows = xray_binaries.engine_rows(binaries, source.name, held)
            run.add(source, [rows], complete)
        run.add(galaxies.GALAXY_LIST, [galaxies.engine_rows()], complete)
        galaxy_ingest.add_passes(
            run,
            complete,
            galaxy_inputs,
            found,
            [*place_parents(pulsars), *xray_binaries.galaxy_parents(binaries)],
        )
        hosts = [] if inputs.planets is None else inputs.planets["host"].to_pylist()
        hosted = [at for at, host in enumerate(hosts) if host]
        del inputs, index
        run.extend(exoplanets.PlanetsExtension(planets, found))
        claims = found.plan.star_claims
        links = planet_wikidata.record_links(planets.records, planets.items, hosted)
        planet_items = planet_wikidata.planet_items(links, claims)
        item_rows, lines = wikidata.attach(
            item_rows,
            items,
            run,
            found.plan,
            simbad_list,
            {qid: hosts[at] for qid, at in planet_items.items()},
        )
        record_items = planet_wikidata.star_items(links, planets.items, claims)
        item_rows, more = wikidata.with_record_items(
            item_rows, items, [(qid, *claims[at]) for at, qid in record_items.items()]
        )
        found.items_placed([*lines, *more])
        item_rows = galaxies.with_items(item_rows, galaxy_ingest.items(galaxy_inputs))
        # A source that is not permanent comes after the permanent sources.
        run.add(WIKIDATA, [item_rows], complete)
        run.add(jmdc.JMDC, [_keep(jmdc.engine_rows(hd_positions), ranges)], complete)
        if max_retired is not None:
            logger.warning(
                "the cap of IDs to retire is %d for this ingest, by override",
                max_retired,
            )
        if max_deleted is not None:
            logger.warning(
                "the cap of links to delete is %d for this ingest, by override",
                max_deleted,
            )
        result = run.commit(max_retired, max_deleted=max_deleted)
    return result, summary(Registry(root), name_ids, item_rows.num_rows)


def _scan[T](paths: list[Path], work: Callable[[Path], T]) -> list[T]:
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(work, paths))


def _table_paths(registry: Registry, slug: str) -> list[Path]:
    directory = registry.table_dir(slug)
    return [] if directory is None else sorted(directory.glob("*.parquet"))


def _digits(ids: np.ndarray) -> np.ndarray:
    """The number of decimal digits of each positive ID."""
    return np.searchsorted(10 ** np.arange(1, 17, dtype=np.int64), ids, "right") + 1


def _point_part(
    path: Path, systems: Path | None
) -> tuple[int, np.ndarray, Counter, np.ndarray]:
    """The rows of a point-source file, the Hp of its Hipparcos-only stars,
    its distances by source, and how many points of the System file of its
    region in `systems` are not where their Point source row is: with no
    `distance` beside a row that has a place, and roots at another `distance`
    than the distance group that places their row."""
    rows = pq.read_table(
        path, columns=["id", "gaia_photometry_source", "hp_mag", *placement.COLUMNS]
    )
    hipparcos_names = pa.array([HIPPARCOS.name, HIPPARCOS_1997.name])
    alone = rows.filter(
        pc.and_(
            pc.is_in(rows["astrometry_source"], hipparcos_names),
            pc.is_null(rows["gaia_photometry_source"]),
        )
    )
    sources = Counter(rows["distance_source"].drop_null().to_pylist())
    apart = np.zeros(2, np.int64)
    if systems is not None and (systems / path.name).exists():
        nodes = pq.read_table(
            systems / path.name, columns=["id", "point", "parent", "distance"]
        )
        at = pc.index_in(nodes["id"], value_set=rows["id"].combine_chunks())
        # A point of another table, such as a pulsar, has no row here.
        seen = pc.and_(nodes["point"], at.is_valid())
        nodes, points = nodes.filter(seen), rows.take(at.filter(seen))
        where = placement.placement(points)
        distance = nodes["distance"].fill_null(np.nan).to_numpy()
        group = points["distance"].fill_null(np.nan).to_numpy()
        root = nodes["parent"].is_null().to_numpy(zero_copy_only=False)
        apart[0] = (where.placed & np.isnan(distance)).sum()
        apart[1] = (
            where.by_group & root & (np.abs(distance - group) > 1e-6 * group)
        ).sum()
    hp = alone["hp_mag"].to_numpy(zero_copy_only=False)
    return rows.num_rows, hp, sources, apart


def _rows(path: Path) -> int:
    return pq.ParquetFile(path).metadata.num_rows


def _metadata_part(path: Path) -> tuple[int, np.ndarray]:
    """The rows of a metadata file, and its live IDs counted by length."""
    rows = pq.read_table(path, columns=["id", "alias_target"])
    live = rows.filter(pc.is_null(rows["alias_target"]))["id"].to_numpy()
    return rows.num_rows, np.bincount(_digits(live), minlength=18)


def _catalogue_part(catalogue: str) -> Callable[[Path], list[str]]:
    def read(path: Path) -> list[str]:
        rows = pq.read_table(
            path, columns=["catalogue_id"], filters=[("catalogue", "=", catalogue)]
        )
        return rows["catalogue_id"].to_pylist()

    return read


def summary(registry: Registry, name_ids: list[str], items: int) -> str:
    """Rows per table, ID lengths, distances by source, the points of the
    systems that are not where their Point source row is, Hipparcos-only
    stars, names and items placed."""
    systems = registry.table_dir(SYSTEM.slug)
    point = _scan(
        _table_paths(registry, POINT_SOURCE.slug),
        lambda path: _point_part(path, systems),
    )
    metadata = _scan(_table_paths(registry, METADATA.slug), _metadata_part)
    orbits = _scan(_table_paths(registry, BINARY_ORBIT.slug), _rows)
    galaxy_rows = _scan(_table_paths(registry, REDSHIFT.slug), _rows)
    white_dwarf_rows = _scan(_table_paths(registry, WHITE_DWARF_FIT.slug), _rows)
    # numpy types `np.sum` of a list as a scalar.
    lengths = np.asarray(
        np.sum([counts for _, counts in metadata], axis=0, dtype=np.int64)
    )
    live = int(lengths.sum())
    lines = [
        "Extrasolar stars",
        f"point-source rows: {sum(n for n, *_ in point):,}",
        f"binary-orbit rows: {sum(orbits):,}",
        f"redshift rows: {sum(galaxy_rows):,}",
        f"white-dwarf-fit rows: {sum(white_dwarf_rows):,}",
        f"metadata rows: {sum(n for n, _ in metadata):,} ({live:,} live)",
        "",
        "ID length (digits) of live IDs:",
    ]
    for length in np.flatnonzero(lengths).tolist():
        count = int(lengths[length])
        lines.append(f"  {length:>2}: {count:>12,} ({count / live:.1%})")

    distances_by_source = sum((found for _, _, found, _ in point), Counter())
    lines += ["", "Distances by source:"]
    lines += [
        f"  {name}: {count:,}" for name, count in distances_by_source.most_common()
    ]
    no_distance, other_distance = sum(
        (apart for *_, apart in point), np.zeros(2, np.int64)
    ).tolist()
    lines += ["", "System rows of a point that is elsewhere (0 expected):"]
    lines.append(f"  no distance, Point source row with a place: {no_distance:,}")
    lines.append(
        "  root at another distance than the group that places its Point"
        f" source row: {other_distance:,}"
    )
    hp = np.concatenate([np.zeros(0)] + [found for _, found, _, _ in point])
    lines += ["", f"Hipparcos stars without a Gaia row: {hp.size:,}"]
    edges = (-np.inf, *MAGNITUDE_BINS, np.inf)
    for low, high in pairwise(edges):
        count = int(((hp >= low) & (hp < high)).sum())
        if low == -np.inf:
            label = f"Hp < {high:g}"
        elif high == np.inf:
            label = f"Hp ≥ {low:g}"
        else:
            label = f"Hp {low:g}–{high:g}"
        lines.append(f"  {label}: {count:,}")
    lines.append(f"  no Hp: {int(np.isnan(hp).sum()):,}")

    files = [
        path
        for region in registry.part_regions("xids")
        for path in registry.part_files("xids", region)
    ]
    links = Counter(
        name
        for names_of in _scan(files, _catalogue_part(IAU_WGSN.catalogue))
        for name in names_of
    )
    # A name whose every link is deleted is placed no more.
    deleted = Counter(
        name
        for names_of in _scan(
            [
                path
                for region in registry.part_regions("deleted")
                for path in registry.part_files("deleted", region)
            ],
            _catalogue_part(IAU_WGSN.catalogue),
        )
        for name in names_of
    )
    found = {name for name, count in links.items() if count > deleted[name]}
    unplaced = sorted(set(name_ids) - found)
    lines += ["", f"IAU names: {len(found):,} placed, {len(unplaced):,} unplaced"]
    lines += [f"  {name}" for name in unplaced]
    # Only the links of the last ingest hold for a source that is not permanent.
    latest = registry.segment_dir(registry.last_ingest) / "xids"
    latest = sorted(latest.glob("*.parquet"))
    placed = sum(
        len(qids) for qids in _scan(latest, _catalogue_part(WIKIDATA.catalogue))
    )
    lines += ["", f"Wikidata items: {placed:,} placed of {items:,} with a claim"]
    return "\n".join(lines) + "\n"
