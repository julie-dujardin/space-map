"""The handover from Gaia DR3 to DR4: the DR4 reader, the claims and the
first DR4 ingest on a registry that DR3 filled."""

import json
from dataclasses import replace
from pathlib import Path

import astropy.units as u
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
from cdshealpix import nested

from space_map_data.download.providers.stars import ultracoolsheet
from space_map_data.download.providers.stars.gaia_bulk import STATS_KEY
from space_map_data.download.providers.stars.gaia_source import current_stars_digest
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import IngestRun, Source, _Union
from space_map_data.extrasolar.exoplanets.sources import ARCHIVE_SOURCE
from space_map_data.extrasolar.ids import cell_of
from space_map_data.extrasolar.registry import Registry, RegistryError
from space_map_data.extrasolar.sources import distances, gaia, wikidata
from space_map_data.extrasolar.sources.distances import ULTRACOOLSHEET
from space_map_data.extrasolar.sources.gaia import GAIA_DR4, BestNeighbours, GaiaReader
from space_map_data.extrasolar.sources.hipparcos import HIPPARCOS
from space_map_data.extrasolar.sources.simbad import SIMBAD
from space_map_data.extrasolar.sources.wikidata import WIKIDATA
from space_map_data.extrasolar.systems.ingest import RunResolver
from space_map_data.extrasolar.systems.registry import RegistryResolver
from space_map_data.extrasolar.tables import METADATA, POINT_SOURCE, TABLES, TableDef
from tests.extrasolar.conftest import table_rows
from tests.extrasolar.test_distances import cds_file, readme
from tests.extrasolar.test_gaia_orbits import solution, solutions
from tests.extrasolar.test_stars import (
    REGION,
    dr4_reader,
    dr4_star,
    empty_table,
    gaia_source,
    parameters,
    write_dr4,
    write_region,
)
from tests.extrasolar.test_systems_ingest import rows_for

NO_BEST = BestNeighbours(np.zeros(0, np.int64), np.zeros(0, np.int64))
# The pass that minted a registry before DR4. No table lists it any more, so
# DR3_ERA_TABLES give it astrometry and a class: a row mints only with data.
DR3_ERA = Source(
    name=gaia.DR3_PASS,
    catalogue="gaia",
    release="dr3",
    home=1,
    kind="star",
    subset=True,
)


def with_dr3_era(table: TableDef, group: str) -> TableDef:
    return replace(
        table,
        groups=tuple(
            replace(g, sources=(*g.sources, DR3_ERA.name)) if g.name == group else g
            for g in table.groups
        ),
    )


DR3_ERA_TABLES = (
    (with_dr3_era(POINT_SOURCE, "astrometry"), *TABLES[1:]),
    with_dr3_era(METADATA, "class"),
)


def place(pixel: int) -> tuple[float, float]:
    """The centre of a level-12 pixel, in deg."""
    lon, lat = nested.healpix_to_lonlat(np.array([pixel], np.uint64), 12)
    return float(lon.to_value(u.deg)[0]), float(lat.to_value(u.deg)[0])


def source(pixel: int, k: int) -> int:
    return (pixel << 35) + k


# DR3 stars, by name.
D1, D2, D3 = source(5000, 1), source(5100, 2), source(5200, 3)
# DR4 stars: A matches D1; B1 and B2 both match D2; C is new; G matches D3
# and fails the DR4 cut; E and F have no parallax in gaia_source.
A, B1, B2, C, G = (
    source(5000, 11),
    source(5100, 12),
    source(5100, 13),
    source(5300, 14),
    source(5200, 15),
)
E, F = source(5400, 16), source(5500, 17)
# W1 and W2 match D4 and D5 for sure, without a 5σ parallax in DR4.
D4, D5 = source(5600, 4), source(5700, 5)
W1, W2 = source(5600, 18), source(5700, 19)
PIXELS = {
    A: 5000,
    B1: 5100,
    B2: 5100,
    C: 5300,
    G: 5200,
    E: 5400,
    F: 5500,
    W1: 5600,
    W2: 5700,
}


def dr4_row(source_id: int, **values) -> dict:
    return dr4_star(source_id, *place(PIXELS[source_id]), 10.0, **values)


@pytest.fixture
def dr4(tmp_path: Path) -> Path:
    """DR4 downloads of one region."""
    root = tmp_path / "gdr4"
    stars = [
        dr4_row(A),
        dr4_row(B1),
        dr4_row(B2),
        dr4_row(C),
        dr4_row(G, ruwe=2.0),
        dr4_row(E, parallax=None, astrometry_origin="nss_two_body_orbit"),
        dr4_row(F, parallax=None, astrometry_origin="nss_two_body_orbit"),
        dr4_row(W1, parallax=1.0, parallax_error=0.5),
        dr4_row(W2, parallax=1.0, parallax_error=0.5),
    ]
    write_region(
        root / "gaia_source", f"GaiaSource_{REGION}.parquet", gaia_source(stars)
    )
    pairs = [
        (A, D1, True),
        (B1, D2, True),
        (B2, D2, True),
        (G, D3, True),
        (C, D1, False),
        (W1, D4, True),
        (W2, D5, True),
    ]
    write_region(
        root / "dr3_neighbourhood",
        f"Dr3Neighbourhood_{REGION}.parquet",
        pa.table(
            {
                "source_id": pa.array([p[0] for p in pairs], pa.int64()),
                "dr3_source_id": pa.array([p[1] for p in pairs], pa.int64()),
                "probable_match": pa.array([p[2] for p in pairs]),
            }
        ),
    )
    motion = {name: 1.0 for name in ("pmra", "pmra_error", "pmdec", "pmdec_error")}
    write_region(
        root / "nss_two_body_orbit",
        f"NssTwoBodyOrbit_{REGION}.parquet",
        solutions(
            [
                solution(E, "Orbital", parallax=20.0, parallax_error=0.5, **motion),
                solution(F, "SB1", parallax=1.0, parallax_error=0.5, **motion),
            ]
        ),
    )
    for table in (*gaia.AP_TABLES, "nss_acceleration_astro", "nss_masses"):
        empty_table(root / table)
    return tmp_path


def reader(tmp_path: Path, best: BestNeighbours = NO_BEST) -> GaiaReader:
    return GaiaReader(
        best,
        dr4_dir=tmp_path / "gdr4",
        workers=2,
    )


def read(tmp_path: Path, best: BestNeighbours = NO_BEST) -> tuple[pa.Table, GaiaReader]:
    found = reader(tmp_path, best)
    rows = pa.concat_tables(list(found.batches(found.regions())))
    return rows, found


def by_id(rows: pa.Table) -> dict[int, dict]:
    return {int(row["catalogue_id"]): row for row in rows.to_pylist()}


def dr3_rows(run: IngestRun, ids: tuple[int, ...]) -> pa.Table:
    """Minting rows of DR3_ERA for the DR3 stars `ids`."""
    rows = [point(d >> 35) for d in ids]
    return rows_for(
        run,
        DR3_ERA,
        {
            "catalogue_id": [str(d) for d in ids],
            "mint": [True] * len(ids),
            **{key: [v for row in rows for v in row[key]] for key in rows[0]},
        },
    )


def dr3_ingest(root: Path) -> dict[int, int]:
    """A first ingest of the DR3 stars D1 and D2; returns their IDs."""
    with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
        run.add(DR3_ERA, [dr3_rows(run, (D1, D2))])
        run.commit()
    found = Registry(root).lookup("gaia", "dr3", [str(D1), str(D2)])
    return {D1: int(found[0]), D2: int(found[1])}


class TestReader:
    """The DR4 rows of one region."""

    def test_claims_only_certain_matches(self, dr4):
        rows, found = read(dr4)
        claims = {k: row["claims"] for k, row in by_id(rows).items()}
        assert claims[A] == [
            {"catalogue": "gaia", "release": "dr3", "catalogue_id": str(D1)}
        ]
        assert claims[G] == [
            {"catalogue": "gaia", "release": "dr3", "catalogue_id": str(D3)}
        ]
        # D2 has two probable matches; C's neighbour is no probable match.
        assert claims[B1] is None and claims[B2] is None and claims[C] is None
        assert found.counts["dr3_with_two"] == 1

    def test_the_dr4_cut_decides_and_no_dr3_value_carries(self, dr4):
        rows, found = read(dr4)
        dr3_values = {"fidelity_v2", "mh_xgboost", "in_oba_golden_sample"}
        assert not dr3_values & set(rows.column_names)
        rows = by_id(rows)
        assert rows[A]["mint"] is True and rows[C]["mint"] is True
        assert rows[G]["mint"] is False
        assert found.flagged(np.array([D1, D3, D2])).tolist() == [False, True, False]
        assert found.counts["dr4_cut_flagged"] == 1

    def test_the_dr4_cut(self):
        """A null flag or RUWE passes: DR4 computes no RUWE for NSS or
        crowded-field astrometry."""
        stars = pa.table(
            {
                "unreliable_astrometry": [False, True, None, False, False, False, None],
                "ruwe": [1.0, 1.0, 1.0, 1.5, 1.0, None, None],
                "parallax": [10.0, 10.0, 10.0, 10.0, 1.0, 10.0, 10.0],
                "parallax_error": [0.1, 0.1, 0.1, 0.1, 0.5, 0.1, 0.1],
            }
        )
        # A weak parallax passes: it is no sign of a spurious star.
        assert gaia.dr4_quality(stars).tolist() == [
            True,
            False,
            True,
            False,
            True,
            True,
            True,
        ]

    def test_an_nss_solution_fills_a_missing_parallax(self, dr4):
        rows, found = read(dr4)
        rows = by_id(rows)
        assert rows[E]["parallax"] == pytest.approx(20.0)
        # F's NSS parallax is under 5σ, so the cut drops it.
        assert F not in rows
        assert found.counts["nss_filled"] == 2

    def test_rows_are_at_their_epoch_and_named_dr4(self, dr4):
        rows = by_id(read(dr4)[0])
        assert rows[C]["epoch"] == pytest.approx(sky.GAIA_EPOCH)
        assert rows[C]["name"] == f"Gaia DR4 {C}"

    def test_a_hipparcos_star_reaches_dr4_through_its_dr3_neighbour(self, dr4):
        best = BestNeighbours(np.array([D1]), np.array([42]))
        rows = by_id(read(dr4, best)[0])
        assert {"catalogue": "hip", "release": "2007", "catalogue_id": "42"} in rows[A][
            "claims"
        ]

    def downloads(self, directory: Path, md5: str) -> str:
        """Complete downloads of every table, reduced from one gaia_source
        region of upstream `md5`; returns their stars digest."""
        stars = directory / gaia.SOURCE_TABLE
        stars.mkdir(parents=True, exist_ok=True)
        name = "gaia_source_000.parquet"
        (stars / "_files.json").write_text(json.dumps({name: [1, md5]}))
        record = json.dumps({"md5": md5, "size": 1})
        table = pa.table({"source_id": pa.array([1], pa.int64())})
        pq.write_table(table.replace_schema_metadata({STATS_KEY: record}), stars / name)
        digest = current_stars_digest(stars)
        for table in (
            gaia.SOURCE_TABLE,
            gaia.NEIGHBOURHOOD_TABLE,
            *gaia.AP_TABLES,
            *gaia.NSS_READ,
        ):
            (directory / table).mkdir(parents=True, exist_ok=True)
            metadata = directory / table / "metadata.json"
            metadata.write_text(json.dumps({"complete": True, "stars_digest": digest}))
        return digest

    def test_an_incomplete_download_fails(self, tmp_path):
        directory = tmp_path / "gdr4"
        self.downloads(directory, "a")
        gaia.check_downloads(directory)
        (directory / "ap_rvs" / "metadata.json").write_text(
            json.dumps({"complete": False})
        )
        with pytest.raises(FileNotFoundError, match="ap_rvs"):
            gaia.check_downloads(directory)
        (directory / "dr3_neighbourhood" / "metadata.json").unlink()
        with pytest.raises(FileNotFoundError, match="dr3_neighbourhood"):
            gaia.check_downloads(directory)

    def test_a_table_reduced_from_older_gaia_source_files_fails(self, tmp_path):
        directory = tmp_path / "gdr4"
        old = self.downloads(directory, "a")
        # gaia_source re-reduced its region; every table but ap_xp followed.
        self.downloads(directory, "b")
        metadata = directory / "ap_xp" / "metadata.json"
        metadata.write_text(json.dumps({"complete": True, "stars_digest": old}))
        with pytest.raises(FileNotFoundError, match="ap_xp: reduced from other"):
            gaia.check_downloads(directory)

    def test_a_neighbourhood_file_holds_only_its_region(self, dr4):
        path = dr4 / "gdr4" / "dr3_neighbourhood" / f"Dr3Neighbourhood_{REGION}.parquet"
        rows = pq.read_table(path)
        stray = pa.table(
            {
                "source_id": pa.array([source(1 << 20, 1)], pa.int64()),
                "dr3_source_id": pa.array([D1], pa.int64()),
                "probable_match": pa.array([True]),
            }
        )
        pq.write_table(pa.concat_tables([rows, stray.cast(rows.schema)]), path)
        with pytest.raises(ValueError, match="outside region"):
            read(dr4)


class TestNamedDr4Rows:
    """The DR4 rows of SIMBAD stars from gaia_named."""

    def test_join_the_pass_where_the_regions_lack_them(self, dr4):
        found = reader(dr4)
        x, d7 = source(5650, 20), source(5650, 7)
        stars = gaia_source(
            [
                dr4_star(x, *place(5650), 10.0, parallax=1.0, parallax_error=0.5),
                dr4_row(W1, parallax=1.0, parallax_error=0.5),
            ]
        )
        stars = stars.select(list(gaia.SOURCE_COLUMNS))
        found.named_dr4 = stars.append_column(
            "dr3_source_id", pa.array([d7, D4], pa.int64())
        )
        rows = pa.concat_tables(list(found.batches(found.regions())))
        ids = rows["catalogue_id"].to_pylist()
        assert ids.count(str(W1)) == 1
        row = by_id(rows)[x]
        assert row["mint"] is False
        assert row["claims"] == claim_of("gaia", "dr3", d7)[0]
        assert row["name"] == f"Gaia DR4 {x}"
        assert (found.counts["named_added"], found.counts["named_in_regions"]) == (1, 1)
        # A named row is no positionable claim, but it keeps its DR3 id.
        assert found.positioned(np.array([d7])).tolist() == [False]
        assert found.weakly_claimed(np.array([d7])).tolist() == [True]


class TestStoredTypes:
    """DR4 values that DR3's types cannot hold."""

    def test_a_dr4_solution_code_and_a_float_stage(self, tmp_path):
        directory = tmp_path / "in"
        # 479: an orbital solution.
        star = dr4_star(C, *place(PIXELS[C]), 10.0, astrometric_params=479)
        ap_xp = parameters("ap_xp", [C], evolstage_flame=[312.5])
        write_dr4(
            directory,
            [star],
            tables={"ap_xp": ap_xp},
        )
        found = dr4_reader(directory)
        root = tmp_path / "registry"
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, found.batches(found.regions()))
            run.commit()
        [row] = table_rows(root, "point-source").to_pylist()
        assert row["astrometric_params_solved"] == 479
        assert row["evolstage_flame"] == pytest.approx(312.5)


class TestHandover:
    """The first DR4 ingest on a registry of DR3 IDs."""

    def ingest(self, dr4: Path, root: Path, max_retired: int | None) -> Registry:
        rows, _ = read(dr4)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            # A later claim of D2 must not keep its DR3 ID alive.
            ra, dec = place(5100)
            hip = rows_for(
                run,
                HIPPARCOS,
                {
                    "catalogue_id": ["77"],
                    "mint": [True],
                    "match_ra": [ra],
                    "match_dec": [dec],
                    "match_mag": [10.0],
                    "match_error": [0.01],
                    "ra": [ra],
                    "dec": [dec],
                    "epoch": [sky.GAIA_EPOCH],
                    "class": ["star"],
                    "claims": [
                        [
                            {
                                "catalogue": "gaia",
                                "release": "dr3",
                                "catalogue_id": str(D2),
                            }
                        ]
                    ],
                },
            )
            run.add(HIPPARCOS, [hip])
            run.commit(max_retired)
        return Registry(root)

    def test_certain_match_keeps_its_id_and_the_rest_retire(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = dr3_ingest(root)
        registry = self.ingest(dr4, root, max_retired=1)
        (kept,) = registry.lookup("gaia", "dr4", [str(A)])
        assert kept == old[D1]
        # The DR3 xid of a kept ID still resolves.
        assert registry.lookup("gaia", "dr3", [str(D1)]).tolist() == [old[D1]]
        # D2 had two probable matches: its ID retires. A later claim of D2
        # joins the claiming row's object, not the old ID.
        old_d2 = np.array([old[D2]])
        assert registry.id_states([sky.region_of(cell_of(old[D2]))]).has_status(
            old_d2, "retired"
        ).tolist() == [True]
        assert registry.lookup("gaia", "dr3", [str(D2)])[0] not in (0, old[D2])
        assert registry.lookup("hip", "2007", ["77"])[0] not in (0, old[D2])

    def test_a_new_star_takes_its_cell_at_the_dr4_epoch(self, dr4, tmp_path):
        root = tmp_path / "registry"
        dr3_ingest(root)
        registry = self.ingest(dr4, root, max_retired=1)
        (new,) = registry.lookup("gaia", "dr4", [str(C)])
        ra, dec = place(PIXELS[C])
        assert cell_of(int(new)) == int(sky.cells(np.array([ra]), np.array([dec]))[0])

    def test_retiring_needs_the_override(self, dr4, tmp_path):
        root = tmp_path / "registry"
        dr3_ingest(root)
        with pytest.raises(RegistryError, match="over the cap of 0"):
            self.ingest(dr4, root, max_retired=None)


class TestUnpositionableMatches:
    """Certain DR4 matches without a 5σ parallax."""

    def test_claim_their_dr3_id_and_never_mint(self, dr4):
        rows, found = read(dr4)
        row = by_id(rows)[W1]
        assert row["claims"] == [
            {"catalogue": "gaia", "release": "dr3", "catalogue_id": str(D4)}
        ]
        assert row["mint"] is False
        assert found.counts["certain_unpositionable"] == 2
        # Only a positionable row stores its DR3 star by DR4.
        assert found.positioned(np.array([D1, D4, D2])).tolist() == [True, False, False]


HIP_OLD = "66"
# A DR3 id that no row of the DR3 ingest stores; HIP 66 claims it.
D6 = source(5800, 6)
# A DR3 star far from HIP 66 that a merge joins to it.
D7 = source(6100, 7)


def point(pixel: int) -> dict[str, list]:
    ra, dec = place(pixel)
    return {
        "match_ra": [ra],
        "match_dec": [dec],
        "match_mag": [10.0],
        "match_error": [0.01],
        "ra": [ra],
        "dec": [dec],
        "epoch": [sky.GAIA_EPOCH],
        "class": ["star"],
    }


def claim_of(catalogue: str, release: str, value: int) -> list:
    return [[{"catalogue": catalogue, "release": release, "catalogue_id": str(value)}]]


def hip_row(run: IngestRun) -> pa.Table:
    return rows_for(
        run,
        HIPPARCOS,
        {
            "catalogue_id": [HIP_OLD],
            "mint": [True],
            "claims": claim_of("gaia", "dr3", D6),
            **point(5800),
        },
    )


class TestReferencedDr3Ids:
    """The first DR4 ingest on a registry of DR3 IDs that other catalogues
    reference."""

    def dr3_registry(self, root: Path) -> dict[object, int]:
        """DR3 IDs of D1, D2, D4 and D5, and a Hipparcos ID that claims the
        DR3 id D6, which no row stores."""
        with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
            run.add(DR3_ERA, [dr3_rows(run, (D1, D2, D4, D5))])
            run.add(HIPPARCOS, [hip_row(run)])
            run.commit()
        registry = Registry(root)
        ids = registry.lookup("gaia", "dr3", [str(d) for d in (D1, D2, D4, D5)])
        (hip,) = registry.lookup("hip", "2007", [HIP_OLD])
        return {**dict(zip((D1, D2, D4, D5), ids.tolist())), HIP_OLD: int(hip)}

    def ingest(self, dr4: Path, root: Path) -> Registry:
        rows, _ = read(dr4)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            run.add(HIPPARCOS, [hip_row(run)])
            # A planet host that names D4.
            host = rows_for(
                run,
                ARCHIVE_SOURCE,
                {
                    "catalogue_id": ["host-1"],
                    "mint": [True],
                    "claims": claim_of("gaia", "dr3", D4),
                    **point(5600),
                },
            )
            run.add(ARCHIVE_SOURCE, [host])
            run.commit(max_retired=10)
        return Registry(root)

    def status(self, registry: Registry, id_: int) -> str:
        states = registry.id_states([sky.region_of(cell_of(id_))])
        for status in ("live", "alias", "retired"):
            if states.has_status(np.array([id_]), status)[0]:
                return status
        raise AssertionError(id_)

    def test_a_referenced_host_keeps_its_id(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        registry = self.ingest(dr4, root)
        assert self.status(registry, old[D4]) == "live"
        assert registry.lookup("gaia", "dr4", [str(W1)]).tolist() == [old[D4]]
        source = ARCHIVE_SOURCE
        found = registry.lookup(source.catalogue, source.release, ["host-1"])
        assert found.tolist() == [old[D4]]

    def test_an_unreferenced_one_retires(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        registry = self.ingest(dr4, root)
        assert self.status(registry, old[D5]) == "retired"
        assert registry.lookup("gaia", "dr4", [str(W2)]).tolist() == [0]

    def test_a_named_star_that_dr4_splits_retires(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        registry = self.ingest(dr4, root)
        assert self.status(registry, old[D2]) == "retired"

    def test_a_hipparcos_id_with_a_dr3_claim_stays(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        registry = self.ingest(dr4, root)
        assert self.status(registry, old[HIP_OLD]) == "live"
        assert registry.lookup("hip", "2007", [HIP_OLD]).tolist() == [old[HIP_OLD]]

    def test_an_id_joined_to_a_reached_object_is_not_superseded(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        rows, _ = read(dr4)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            # A second claim of a DR4 row joined D2's ID to the object of D1.
            run.unions.append(
                _Union(old[D1], old[D2], "test", "a row", "second claim", False)
            )
            run._roots = None
            run.add(HIPPARCOS, [hip_row(run)])
            assert run._superseded is not None
            superseded = run._superseded.tolist()
            run.abort()
        assert old[D1] not in superseded
        assert old[D2] not in superseded

    def test_only_live_unreached_ids_are_superseded(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
            run.add(DR3_ERA, [dr3_rows(run, (D1, D2, D4))])
            run.add(HIPPARCOS, [hip_row(run)])
            run.commit(max_retired=1)
        assert self.status(Registry(root), old[D5]) == "retired"
        rows, _ = read(dr4)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            run.add(HIPPARCOS, [hip_row(run)])
            assert run._superseded is not None
            # D2 has two probable DR4 matches; D5 retired before the switch.
            assert run._superseded.tolist() == [old[D2]]
            run.abort()

    def test_weak_matches_keep_their_ids_by_a_distance_row(self, dr4, tmp_path):
        root = tmp_path / "registry"
        old = self.dr3_registry(root)
        rows, found = read(dr4)
        stored = distances.StoredGaia(
            np.zeros(0, np.int64),
            np.zeros(0, np.int64),
            found.positioned,
            found.flagged,
            found.weakly_claimed,
        )
        # An UltracoolSheet row claims D5, a cluster member D4.
        ucs = tmp_path / "ucs"
        ucs.mkdir()
        ra, dec = place(5700)
        (ucs / ultracoolsheet.MAIN_FILE).write_text(
            "exoplanet,sourceID_Gaia_DR3,ra_j2000_formula,dec_j2000_formula,"
            "pmra_formula,pmdec_formula,dist_formula,disterr_formula,"
            "dist_formula_source,G_Gaia\n"
            f"N,{D5},{ra},{dec},null,null,30.0,1.0,dist_plx_formula,10.0\n"
        )
        clusters_dir = tmp_path / "clusters"
        clusters_dir.mkdir()
        clusters = cds_file(
            clusters_dir,
            distances.CLUSTERS_FILE,
            [
                ("Name", "A20"),
                ("Type", "A1"),
                ("dist16", "F15.8"),
                ("dist50", "F15.8"),
                ("dist84", "F15.8"),
            ],
            [
                {
                    "Name": "NGC_1",
                    "Type": "o",
                    "dist16": 990.0,
                    "dist50": 1000.0,
                    "dist84": 1010.0,
                }
            ],
        )
        ra, dec = place(5600)
        members = cds_file(
            clusters_dir,
            distances.MEMBERS_FILE,
            [
                ("Name", "A20"),
                ("GaiaDR3", "I19"),
                ("inrj", "I1"),
                ("inrt", "I1"),
                ("Prob", "F20.18"),
                ("RAdeg", "F24.20"),
                ("DEdeg", "E22.16"),
                ("pmRA", "E23.17"),
                ("pmDE", "E23.17"),
            ],
            [
                {
                    "Name": "NGC_1",
                    "GaiaDR3": D4,
                    "inrj": 1,
                    "inrt": 1,
                    "Prob": 0.9,
                    "RAdeg": ra,
                    "DEdeg": dec,
                    "pmRA": 0.0,
                    "pmDE": 0.0,
                }
            ],
        )
        readme(clusters_dir, clusters, members)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            run.add(distances.ULTRACOOLSHEET, [distances.ultracool_rows(stored, ucs)])
            run.add(
                distances.HUNT_REFFERT_2024,
                [distances.cluster_rows(stored, clusters_dir)],
            )
            run.commit(max_retired=10)
        registry = Registry(root)
        assert self.status(registry, old[D4]) == "live"
        assert self.status(registry, old[D5]) == "live"
        point = {r["id"]: r for r in table_rows(root, "point-source").to_pylist()}
        assert point[old[D4]]["distance_source"] == "hunt-reffert-2024"
        assert point[old[D4]]["distance"] == pytest.approx(1000.0)
        assert point[old[D5]]["distance_source"] == "ultracoolsheet"
        assert point[old[D5]]["distance"] == pytest.approx(30.0)

    def test_a_survivor_that_another_catalogue_minted_is_not_superseded(
        self, dr4, tmp_path
    ):
        root = tmp_path / "registry"

        def hip(run: IngestRun, claims: list) -> pa.Table:
            values = {"catalogue_id": [HIP_OLD], "mint": [True], "claims": claims}
            return rows_for(run, HIPPARCOS, values | point(5800))

        with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
            run.add(HIPPARCOS, [hip(run, [None])])
            run.commit()
        (survivor,) = Registry(root).lookup("hip", "2007", [HIP_OLD])
        with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
            run.add(DR3_ERA, [dr3_rows(run, (D7,))])
            run.add(HIPPARCOS, [hip(run, [None])])
            run.commit()
        (loser,) = Registry(root).lookup("gaia", "dr3", [str(D7)])
        # HIP 66 claims D7: the older Hipparcos ID survives the merge.
        with IngestRun.start(root, root / "backup", *DR3_ERA_TABLES) as run:
            run.add(DR3_ERA, [dr3_rows(run, (D7,))])
            run.add(HIPPARCOS, [hip(run, claim_of("gaia", "dr3", D7))])
            run.commit()
        registry = Registry(root)
        assert registry.live_end(np.array([loser])).tolist() == [survivor]
        rows, _ = read(dr4)
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            run.add(HIPPARCOS, [hip(run, [None])])
            assert run._superseded is not None
            assert survivor not in run._superseded.tolist()
            run.commit(max_retired=10)
        registry = Registry(root)
        assert self.status(registry, survivor) == "live"
        assert registry.lookup("hip", "2007", [HIP_OLD]).tolist() == [survivor]


class TestThirdPartyDr3Ids:
    """Catalogue rows that name a star by its Gaia DR3 id reach it after the
    switch to DR4: D1 through its positionable certain match A, D4 through
    the weak certain match W1, which their references keep alive. W1 comes
    from its region, or from the named and host rows when the region lacks it."""

    CLAIMS = (
        (SIMBAD, "simbad-1", D1),
        (SIMBAD, "simbad-4", D4),
        (ARCHIVE_SOURCE, "host-4", D4),
        (ULTRACOOLSHEET, "ucs-1", D1),
        (WIKIDATA, "Q1", D1),
    )

    def ingest(
        self, dr4: Path, root: Path, named: bool
    ) -> tuple[Registry, dict[str, list], int]:
        gaia_reader = reader(dr4)
        if named:
            path = dr4 / "gdr4" / "gaia_source" / f"GaiaSource_{REGION}.parquet"
            stars = pq.read_table(path)
            pq.write_table(stars.filter(pc.not_equal(stars["source_id"], W1)), path)
            weak = gaia_source([dr4_row(W1, parallax=1.0, parallax_error=0.5)])
            gaia_reader.named_dr4 = weak.append_column(
                "dr3_source_id", pa.array([D4], pa.int64())
            )
        rows = pa.concat_tables(list(gaia_reader.batches(gaia_reader.regions())))
        found: dict[str, list] = {}
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            for source in dict.fromkeys(s for s, _, _ in self.CLAIMS):
                batch = [
                    rows_for(
                        run,
                        source,
                        {
                            "catalogue_id": [name],
                            "mint": [source.permanent and not source.claim_only],
                            "claims": claim_of("gaia", "dr3", dr3),
                            **point(dr3 >> 35),
                        },
                    )
                    for s, name, dr3 in self.CLAIMS
                    if s == source
                ]
                run.add(source, [pa.concat_tables(batch)])
            # Wikidata looks its claims up in the run's links.
            wanted = [("gaia", "dr3", str(d)) for d in (D1, D4)]
            spots = pa.table(
                {
                    "match_ra": [place(d >> 35)[0] for d in (D1, D4)],
                    "match_dec": [place(d >> 35)[1] for d in (D1, D4)],
                }
            )
            keys = wikidata._keys(run, spots, wanted)
            found["wikidata"] = [keys.get(claim, 0) for claim in wanted]
            # WDS and El-Badry components resolve through the systems resolver.
            ids = pa.array([D1, D4], pa.int64())
            found["run"] = RunResolver(run, True).keys("gaia", "dr3", ids).tolist()
            run.commit(max_retired=10)
        registry = Registry(root)
        found["registry"] = RegistryResolver(registry).keys("gaia", "dr3", ids).tolist()
        return registry, found, gaia_reader.counts.get("named_added", 0)

    @pytest.mark.parametrize("named", [False, True])
    def test_every_path_reaches_the_kept_ids(self, dr4, tmp_path, named):
        root = tmp_path / "registry"
        old = TestReferencedDr3Ids().dr3_registry(root)
        registry, found, added = self.ingest(dr4, root, named)
        assert added == int(named)
        expected = [old[D1], old[D4]]
        assert found == {"wikidata": expected, "run": expected, "registry": expected}
        assert registry.lookup("gaia", "dr3", [str(D1), str(D4)]).tolist() == expected
        assert registry.lookup("gaia", "dr4", [str(A), str(W1)]).tolist() == expected
        for source, name, dr3 in self.CLAIMS:
            if source.claim_only:
                continue
            (key,) = registry.lookup(source.catalogue, source.release, [name])
            assert key == old[dr3], name
