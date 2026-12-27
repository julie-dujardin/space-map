"""The DR4 members of the Magellanic Clouds, placed on their Cloud's surface."""

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.download.providers.stars.gaia_bulk import write_chunk
from space_map_data.download.providers.stars.gaia_magellanic import (
    MEMBER_GSPPHOT,
    SCORES,
)
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import distance, tree
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import gaia, magellanic
from space_map_data.extrasolar.sources.distances import MAGELLANIC_CLOUDS
from space_map_data.extrasolar.sources.gaia import GAIA_DR4
from space_map_data.extrasolar.sources.magellanic import (
    CLOUD_NAMES,
    OLD,
    YOUNG,
    CloudHosts,
    Members,
)
from space_map_data.extrasolar.tables import POINT_SOURCE
from space_map_data.galaxy.surfaces import Depth
from tests.extrasolar.conftest import table_rows
from tests.extrasolar.test_gaia_dr4 import place, source
from tests.extrasolar.test_stars import (
    REGION,
    dr4_reader,
    dr4_star,
    gaia_source,
    parameters,
    write_dr4,
    write_region,
)

LMC, SMC = CLOUD_NAMES.index("lmc"), CLOUD_NAMES.index("smc")
# kpc. Near and far component of every line of sight of the stub surfaces.
SHARE = (0.7, 0.3)
CENTRE = (49.0, 51.0)
THICKNESS = (0.5, 1.0)


class Stub:
    """A surface with the same two components on every line of sight; the
    near one has the floor thickness, and `warp` everywhere."""

    def __init__(self, warp: float = 0.0, scale: float = 1.0) -> None:
        self.warp, self.scale = warp, scale

    def depth(self, ra: np.ndarray, dec: np.ndarray) -> Depth:
        n = ra.size

        def pair(values: tuple) -> np.ndarray:
            return np.tile(np.array(values, np.float64), (n, 1))

        return Depth(
            share=pair(SHARE),
            distance=pair(CENTRE) * self.scale,
            thickness=pair(THICKNESS),
            reach=np.zeros(n),
            warp=np.full(n, self.warp),
            floored=np.tile(np.array([True, False]), (n, 1)),
        )


def stubs() -> dict:
    return {
        ("lmc", YOUNG): Stub(warp=0.4),
        ("lmc", OLD): Stub(),
        ("smc", YOUNG): Stub(scale=1.25),
        ("smc", OLD): Stub(scale=1.25),
    }


class TestPopulation:
    """Which surface a star takes, from its CMD place at its Cloud."""

    def test_rule(self):
        stars = [
            # LMC: a red giant is on the disc, the young surface.
            (LMC, -1.0, 1.2, False, YOUNG),
            # A variable on the horizontal branch: an RR Lyrae star, old.
            (LMC, 0.6, 0.5, True, OLD),
            # The same place, not variable: a red clump or MS star.
            (LMC, 0.6, 0.5, False, YOUNG),
            # SMC: a red giant is old.
            (SMC, -1.0, 1.2, False, OLD),
            # The blue main sequence, a yellow and a red supergiant are young.
            (SMC, -2.0, 0.0, False, YOUNG),
            (SMC, -3.0, 0.7, False, YOUNG),
            (SMC, -6.0, 1.8, False, YOUNG),
            # No colour: the red giants' surface of each Cloud.
            (LMC, 0.0, np.nan, False, YOUNG),
            (SMC, -5.0, np.nan, False, OLD),
            (LMC, -5.0, np.nan, True, OLD),
            (SMC, 0.0, np.nan, False, OLD),
        ]
        cloud, g, colour, variable, expected = (np.array(c) for c in zip(*stars))
        found = magellanic.population(
            cloud, g.astype(float), colour.astype(float), variable.astype(bool)
        )
        assert found.tolist() == expected.tolist()

    def test_pseudocolour(self):
        colour, error = magellanic.bp_rp_from_pseudocolour(
            np.array([1.50, 1.10, 1.95, np.nan]), np.array([0.01, 0.01, 0.01, 0.01])
        )
        assert colour[0] == pytest.approx(1.1025)
        # Past the table, the nearest end.
        assert colour[1] == pytest.approx(3.33) and colour[2] == pytest.approx(-0.23)
        assert np.isnan(colour[3])
        # The error through the slope: 0.07 mag per 0.04 µm⁻¹ at 1.50.
        assert error[0] == pytest.approx(0.0175)


class TestPlace:
    """The depth of a star on its surface."""

    def test_draws_are_fixed_per_id(self):
        ids = np.arange(1, 20_001, dtype=np.int64) * 7919
        pick, offset = magellanic.draws(ids)
        again = magellanic.draws(ids)
        assert np.array_equal(pick, again[0]) and np.array_equal(offset, again[1])
        assert ((pick > 0) & (pick < 1)).all()
        assert np.abs(offset).max() <= magellanic.MAX_SIGMA
        assert offset.mean() == pytest.approx(0.0, abs=0.03)
        assert offset.std() == pytest.approx(1.0, abs=0.03)

    def test_components_by_share(self):
        ids = np.arange(1, 10_001, dtype=np.int64)
        n = ids.size
        where = magellanic.place(
            stubs(),
            np.full(n, LMC),
            np.full(n, YOUNG),
            np.full(n, 80.0),
            np.full(n, -69.0),
            ids,
        )
        # The bounds are the thickness of the star's component.
        sigma = where.upper - where.distance
        assert where.distance - where.lower == pytest.approx(sigma)
        assert set(np.round(sigma).tolist()) == {500.0, 1000.0}
        far = sigma > 750
        assert far.mean() == pytest.approx(SHARE[1], abs=0.02)
        centre = np.where(far, CENTRE[1], CENTRE[0]) * 1000
        assert np.abs(where.distance - centre).max() <= 3 * sigma.max()
        assert np.mean(where.distance[~far]) == pytest.approx(49_000.0, abs=20.0)
        # Only the near component has the floor.
        assert np.array_equal(where.floored, ~far)
        assert where.warp == pytest.approx(np.full(n, 0.4))

    def test_centre_without_ids(self):
        where = magellanic.place(
            stubs(),
            np.array([LMC, SMC, -1]),
            np.array([YOUNG, OLD, YOUNG]),
            np.zeros(3),
            np.zeros(3),
            None,
        )
        assert where.distance[:2].tolist() == pytest.approx([49_000.0, 61_250.0])
        assert np.isnan(where.distance[2])


# DR4 members in REGION, at pixel 6000.
M1, M2, M3, M4, M5, M6, M7, M8 = (source(6000, k) for k in range(1, 9))
RA, DEC = place(6000)
WEAK = {"parallax": 0.01, "parallax_error": 0.05}


def member(source_id: int, **values) -> dict:
    return dr4_star(source_id, RA, DEC, 18.0, **(WEAK | values))


def scored(rows: list[dict], scores: list[tuple[float, float]]) -> pa.Table:
    table = gaia_source(rows)
    for name, values in zip(SCORES, zip(*scores, strict=True), strict=True):
        table = table.append_column(name, pa.array(values, pa.float32()))
    return table


def crowded(rows: list[tuple[int, int | None, str]]) -> pa.Table:
    """Crowded-field rows: source_id, gaia_source_id and region_name."""
    n = len(rows)
    floats = {
        name: pa.array([0.0] * n, pa.float32())
        for name in ("pmra", "pmdec", "pmra_error", "pmdec_error")
    }
    return pa.table(
        {
            "source_id": pa.array([r[0] for r in rows], pa.int64()),
            "region_name": pa.array([r[2] for r in rows]),
            "gaia_source_id": pa.array([r[1] for r in rows], pa.int64()),
            "ref_epoch": pa.array([2017.5] * n),
            "ra": pa.array([RA] * n),
            "dec": pa.array([DEC] * n),
            "ra_error": pa.array([1.0] * n, pa.float32()),
            "dec_error": pa.array([1.0] * n, pa.float32()),
            "parallax": pa.array([0.1] * n, pa.float32()),
            "parallax_error": pa.array([0.5] * n, pa.float32()),
            **floats,
            "astrometric_params": pa.array([95] * n, pa.int16()),
            "astrometric_excess_noise": pa.array([0.0] * n, pa.float32()),
            "visibility_periods_used": pa.array([20] * n, pa.int16()),
            "ipd_gof_harmonic_amplitude": pa.array([0.0] * n, pa.float32()),
            "nu_eff_used_in_astrometry": pa.array([1.5] * n, pa.float32()),
            "pseudocolour": pa.array([1.48] * n, pa.float32()),
            "pseudocolour_error": pa.array([0.02] * n, pa.float32()),
            "phot_g_mean_flux_over_error": pa.array([10.0] * n, pa.float32()),
            "phot_g_mean_mag": pa.array([20.8] * n, pa.float32()),
        }
    )


@pytest.fixture
def downloads(tmp_path: Path) -> Path:
    """DR4 downloads of REGION with members of both Clouds."""
    # M1 is in the main gaia_source file with an ap_xp row of the standard fit.
    write_dr4(
        tmp_path,
        [member(M1)],
        tables={"ap_xp": parameters("ap_xp", [M1], teff_gspphot=[6000.0])},
    )
    root = tmp_path / "gdr4"
    write_region(
        root / "lmc_smc_source",
        f"gaia_source_{REGION}.parquet",
        scored(
            [
                member(M1),
                member(M2),
                # A poor fit invalidates even a strong parallax.
                member(M6, ruwe=2.0, parallax=1.0, parallax_error=0.05),
                # Its own 5σ parallax: a foreground star of the field.
                member(M7, parallax=1.0, parallax_error=0.05),
                # Under the clean cut of both scores.
                member(M8),
            ],
            [(0.9, 0.0), (0.0, 0.8), (0.9, 0.0), (0.5, 0.0), (0.005, 0.005)],
        ),
    )
    write_region(
        root / "lmc_smc_crowded_field",
        f"crowded_field_source_{REGION}.parquet",
        crowded(
            [
                # Not in gaia_source.
                (M3, None, "LMC"),
                # In gaia_source under its own id, with no score.
                (M4, M4, "SMC"),
                # A duplicate of a scored row.
                (M5, M1, "LMC"),
            ]
        ),
    )
    members = root / "lmc_smc_members"
    members.mkdir()
    (members / "_MD5SUM.txt").write_text(
        "0" * 32
        + "  ./data/LmcSmcMembers-0.parquet\n"
        + "1" * 32
        + "  ./data/LmcSmcMembers-1.parquet\n"
    )
    write_chunk(
        pa.table({"source_id": pa.array([], pa.int64())}),
        {"md5": "1" * 32},
        members / "LmcSmcMembers-1.parquet",
    )
    pq.write_table(pa.table({"source_id": [M1]}), members / "obsolete.parquet")
    write_region(
        root / "lmc_smc_rrlyrae",
        f"vari_rrlyrae_{REGION}.parquet",
        pa.table({"source_id": [M1]}),
    )
    write_chunk(
        pa.table(
            {
                "source_id": pa.array([M1, M2], pa.int64()),
                **{
                    name: pa.array(
                        [4800.0, 4500.0] if name == "teff_gspphot" else [None, None],
                        pa.string() if name == "libname_gspphot" else pa.float32(),
                    )
                    for name in MEMBER_GSPPHOT
                },
            }
        ),
        {"md5": "0" * 32},
        members / "LmcSmcMembers-0.parquet",
    )
    return tmp_path


def read(downloads: Path) -> tuple[pa.Table, gaia.GaiaReader]:
    members = Members.read(downloads / "gdr4", stubs)
    reader = dr4_reader(downloads, members=members)
    rows = pa.concat_tables(list(reader.batches(reader.regions())))
    return rows, reader


def test_map_catalogue_requires_matching_reductions(downloads, monkeypatch):
    from space_map_data.galaxy import cloud_maps

    root = downloads / "gdr4"
    # The real surfaces are derived data that CI lacks.
    read = cloud_maps.magellanic.Members.read
    monkeypatch.setattr(
        cloud_maps.magellanic.Members, "read", lambda directory: read(directory, stubs)
    )
    monkeypatch.setattr(
        gaia.gaia_source, "current_stars_digest", lambda directory: "stars"
    )
    for table in (
        gaia.SOURCE_TABLE,
        gaia.NEIGHBOURHOOD_TABLE,
        *gaia.AP_TABLES,
        *gaia.NSS_READ,
    ):
        (root / table / "metadata.json").write_text(
            json.dumps({"complete": True, "stars_digest": "stars"})
        )
    digest = magellanic.members_digest(root / "lmc_smc_members")
    for folder in root.glob("lmc_smc_*"):
        (folder / "metadata.json").write_text(
            json.dumps({"complete": True, "members_digest": digest})
        )
    assert len(cloud_maps.catalogue(root)) == 6
    nss = root / next(iter(gaia.NSS_TABLES)) / "metadata.json"
    valid = nss.read_text()
    nss.write_text(json.dumps({"complete": True, "stars_digest": "old"}))
    with pytest.raises(FileNotFoundError, match="reduced from other gaia_source"):
        cloud_maps.catalogue(root)
    nss.write_text(valid)
    crowded_dir = root / "lmc_smc_crowded_field"
    (crowded_dir / "_files.json").write_text("{}")
    for record in (
        {"complete": True, "members_digest": "old"},
        {"complete": False, "members_digest": digest},
    ):
        (crowded_dir / "metadata.json").write_text(json.dumps(record))
        with pytest.raises(FileNotFoundError, match="lmc_smc_crowded_field"):
            cloud_maps.catalogue(root)


class TestReader:
    """The members join the stars of their region."""

    @pytest.mark.parametrize("stale", [False, True])
    def test_manifest(self, downloads, stale):
        root = downloads / "gdr4"
        assert len(Members.read(root, stubs).members) == 1
        path = root / "lmc_smc_members/LmcSmcMembers-0.parquet"
        if stale:
            write_chunk(pq.read_table(path), {"md5": "2" * 32}, path)
        else:
            path.unlink()
        for load in (magellanic.check_downloads, Members.read):
            with pytest.raises(FileNotFoundError, match="LmcSmcMembers-0"):
                load(root)

    def test_members_mint_and_take_their_cloud_fit(self, downloads):
        rows, reader = read(downloads)
        found = {int(r["catalogue_id"]): r for r in rows.to_pylist()}
        assert set(found) == {M1, M2, M3, M4, M6, M7}
        assert {k for k, r in found.items() if r["mint"]} == {M1, M2, M3, M4, M6, M7}
        # The Cloud-prior GSP-Phot replaces the standard fit.
        assert found[M1]["teff_gspphot"] == pytest.approx(4800.0)
        assert found[M2]["teff_gspphot"] == pytest.approx(4500.0)
        assert found[M3]["pseudocolour_error"] == pytest.approx(0.02)
        assert reader.counts["members"] == 6
        assert reader.counts["members_flagged"] == 0
        assert reader.counts["members_crowded"] == 2

    def test_region_without_members(self, downloads):
        members = replace(
            Members.read(downloads / "gdr4", stubs), source={}, crowded={}
        )
        reader = dr4_reader(downloads, members=members)
        list(reader.batches(reader.regions()))
        assert reader.counts["members"] == 0
        assert reader.counts["members_crowded"] == 0

    def test_usable(self):
        rows = pa.table(
            {
                "ra": [80.0, None, 80.0, 80.0],
                "dec": [-70.0, -70.0, 91.0, -70.0],
                "phot_g_mean_mag": [18.0, 18.0, 18.0, np.nan],
            }
        )
        assert gaia.usable_member(rows).tolist() == [True, False, False, False]

    def test_placed(self, downloads):
        _, reader = read(downloads)
        placed = pa.concat_tables(reader.placed).to_pylist()
        by_id = {row["source_id"]: row for row in placed}
        assert by_id[M1]["magellanic_population"] == OLD
        assert set(by_id) == {M1, M2, M3, M4, M6}
        clouds = {k: row["magellanic_cloud"] for k, row in by_id.items()}
        assert clouds == {M1: "lmc", M2: "smc", M3: "lmc", M4: "smc", M6: "lmc"}
        # G 20.8 at the SMC with a red pseudocolour: a red giant, old.
        assert by_id[M4]["magellanic_population"] == OLD
        assert by_id[M3]["magellanic_population"] == YOUNG
        for row in by_id.values():
            assert row["distance_lower"] < row["distance"] < row["distance_upper"]
        _, again = read(downloads)
        assert pa.concat_tables(again.placed).equals(pa.concat_tables(reader.placed))

    def test_ingest(self, downloads, tmp_path):
        rows, reader = read(downloads)
        root = tmp_path / "root"
        with IngestRun.start(root, root / "backup") as run:
            run.add(GAIA_DR4, [rows])
            run.add(
                MAGELLANIC_CLOUDS,
                [magellanic.engine_rows(table) for table in reader.placed or []],
            )
            run.commit()
        registry = Registry(root)
        ids = registry.lookup("gaia", "dr4", [str(M2), str(M7)])
        point = {r["id"]: r for r in table_rows(root, POINT_SOURCE.slug).to_pylist()}
        on_surface, own = point[int(ids[0])], point[int(ids[1])]
        assert on_surface["distance_source"] == "magellanic-clouds"
        assert on_surface["distance_method"] == magellanic.SURFACE
        assert on_surface["magellanic_cloud"] == "smc"
        assert own["distance_source"] is None


class TestCloudHosts:
    """The star clusters and nebulae of the Clouds."""

    def test_candidate(self):
        loads = []

        def load() -> dict:
            loads.append(1)
            return stubs()

        hosts = CloudHosts({101: "lmc", 202: "smc"}, load)
        none = hosts.candidate(
            np.array([0, 7]), np.zeros(2), np.zeros(2), np.full(2, YOUNG)
        )
        assert np.isnan(none.distance).all() and not loads
        host = np.array([101, 202, 7])
        kind = hosts.cluster_population(host, np.array([12_000.0, 500.0, np.nan]))
        assert kind.tolist() == [OLD, YOUNG, YOUNG]
        found = hosts.candidate(host, np.zeros(3), np.zeros(3), kind)
        assert found.distance[:2] * 1e6 == pytest.approx([49_000.0, 61_250.0])
        assert found.error[0] * 1e6 == pytest.approx(500.0)
        assert np.isnan(found.distance[2])
        assert found.method == magellanic.SURFACE
        assert len(loads) == 1

    def test_clusters(self, tmp_path):
        population = pa.table(
            {
                "id": pa.array([1, 2, 3], pa.int64()),
                "ra": [80.0, 80.0, 150.0],
                "dec": [-69.0, -69.0, 10.0],
                # The second has a distance of its own.
                "distance": [49591.0, 47_000.0, None],
                "distance_error": [None, 900.0, None],
                "distance_method": ["host", "cmd", None],
                "age": [12_000.0, None, None],
            }
        )
        # Galaxy 101 is the LMC, at 49.59 kpc; 102 another galaxy.
        galaxies = distance.Adopted(
            np.array([0.04959, 3.0]),
            np.array([0.0005, 0.1]),
            pa.array(["eclipsing-binary", "trgb"]),
        )
        adopted, details = tree._cluster_distances(
            Registry(tmp_path),
            1,
            population,
            np.array([1, 2, 3]),
            np.array([101, 101, 102]),
            np.array([101, 102]),
            galaxies,
            0,
            CloudHosts({101: "lmc"}, stubs),
        )
        assert details["magellanic_cloud"].to_pylist() == ["lmc", None, None]
        assert adopted.distance * 1e6 == pytest.approx([49_000.0, 47_000.0, 3e6])
        assert adopted.method.to_pylist() == [magellanic.SURFACE, "cmd", "host"]
