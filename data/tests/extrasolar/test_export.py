import json
import os
import shutil
import socket
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.planets.families import SOLAR_RADIUS_KM
from space_map_data.constants.stars import binaries
from space_map_data.constants.stars.binaries import BINARIES
from space_map_data.constants.stars.families import FAMILIES, MASK_COLUMNS, TREES
from space_map_data.export import sitemap, swap
from space_map_data.export.extrasolar import (
    build,
    census,
    container,
    galaxy_tree,
    nebulae,
    population,
    radius,
    render,
    shapes,
    systems,
    tiles,
)
from space_map_data.export.extrasolar.build import (
    FAMILIES_FILE,
    export_extrasolar,
)
from space_map_data.export.extrasolar.container import Column
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.export.groups import star_family, star_lineup
from space_map_data.export.swap import ExportRefused
from space_map_data.extrasolar import families, ids, placement, sky, surface
from space_map_data.extrasolar.interiors import inputs
from space_map_data.extrasolar.registry import Registry, RegistryBusy
from space_map_data.extrasolar.sky import propagate
from space_map_data.extrasolar.sources.gaia import MAX_RUWE
from space_map_data.extrasolar.sources.hipparcos import g_estimate
from space_map_data.extrasolar.tables import (
    EXTENDED,
    GALAXY_GROUP,
    METADATA,
    POINT_SOURCE,
    POPULATION,
    PULSAR_TIMING,
    REDSHIFT,
    SYSTEM_MEMBER,
    SYSTEM_STAR,
    TABLES,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)
from tests.conftest import removals_done
from tests.extrasolar.export_registry import (
    HOST,
    Held,
    Node,
    galaxy,
    nebula,
    planet,
    random_stars,
    star,
    write_registry,
)


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    """Tiles, nodes and batches small enough to split a few hundred stars."""
    monkeypatch.setitem(tiles.MAX_ROWS, "metadata", 12)
    monkeypatch.setitem(tiles.MAX_ROWS, "point-source", 4)
    monkeypatch.setitem(tiles.MAX_ROWS, "binary-orbit", 2)
    monkeypatch.setattr(render, "NODE_ROWS", 6)
    monkeypatch.setattr(render, "BATCH_ROWS", 40)


@pytest.fixture
def out(tmp_path):
    return tmp_path / "space-map-extrasolar"


def bit(family: str) -> int:
    """The bit of a family in its Metadata mask column."""
    return families.column_bit(family)[1]


def _special() -> list[dict]:
    return [
        star(10.0, 5.0, 2.0, gaia=False, snr=3),  # no 5σ parallax
        star(11.0, 5.0, 50.0, gaia=False, v_i=1.0, name="Hipparcos only"),
        star(12.0, 5.0, 20.0, flagged=True),  # flagged, not rendered
        star(13.0, 5.0, 20.0, flagged=True, hipparcos=True),  # flagged, matched
        star(14.0, 5.0, 20.0),
        star(15.0, 5.0, 20.0, g=None),  # no magnitude
        star(16.0, 5.0, 2.0, snr=3, distance=800.0),  # placed by the group
        star(17.0, 5.0, 20.0, distance=900.0),  # the parallax wins
        star(18.0, 5.0, 20.0, flagged=True, simbad=True, distance=300.0),
        star(19.0, 5.0, 20.0, flagged=True, simbad=True),  # flagged parallax
        star(20.0, 5.0, 20.0, flagged=True, distance=300.0),  # not rendered
        star(21.0, 5.0, 30.0, gaia=False, simbad=True),  # SIMBAD at J2000
        star(22.0, 5.0, 30.0, g=None, simbad=True),  # G from SIMBAD V and B - V
    ]


def _files(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _placed_by_group(row: dict) -> bool:
    positioned = row["parallax"] / row["parallax_error"] > 5
    flagged = (row.get("ruwe") or 0) > MAX_RUWE
    return row.get("distance") is not None and (flagged or not positioned)


def _expected_position(row: dict, parallax: float | None = None) -> np.ndarray:
    """`parallax` stands for the row's own, as an orbit solution's does."""
    ra, dec = np.array([row["ra"]]), np.array([row["dec"]])
    if row["epoch"] != render.EPOCH:
        ra, dec = propagate(
            ra,
            dec,
            np.array([row["pmra"]], np.float32).astype(float),
            np.array([row["pmdec"]], np.float32).astype(float),
            render.EPOCH - row["epoch"],
        )
    # The table stores parallax and distance as float32.
    if _placed_by_group(row):
        d = float(np.float32(row["distance"]))
    else:
        d = 1000 / float(np.float32(row["parallax"] if parallax is None else parallax))
    ra, dec = np.radians(ra[0]), np.radians(dec[0])
    return d * np.array(
        [np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)]
    )


class TestExport:
    """Tiles, the render tree and metadata.json of a synthetic registry."""

    def test_physical_parameters_bounds_and_provenance_round_trip(self, tmp_path, out):
        physical = {
            "radius_gspphot": 0.2,
            "radius_gspphot_lower": 0.18,
            "radius_gspphot_upper": 0.22,
            "teff_gspphot": 3000.0,
            "gspphot_source": "gaia-dr4",
            "radius_flame": 0.21,
            "lum_flame": 0.0031,
            "mass_flame": 0.25,
            "mass_flame_lower": 0.24,
            "age_flame": 8.5,
            "evolstage_flame": 105,
            "flags_flame": "00",
            "flame_source": "gaia-dr4",
        }
        built = write_registry(
            tmp_path / "reg", [star(10.0, 5.0) | physical, star(11.0, 5.0)]
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        measured_record = reader.lookup(str(built.ids[0]))
        unknown_record = reader.lookup(str(built.ids[1]))
        assert measured_record is not None and unknown_record is not None
        measured = measured_record.rows["point-source"]
        unknown = unknown_record.rows["point-source"]
        for name, value in physical.items():
            assert measured[name] == (
                value if isinstance(value, str) else pytest.approx(value)
            )
            assert unknown[name] is None

    def test_families_of_each_star(self, tmp_path, out):
        dwarf = {"evolstage_flame": 250, "mass_flame": 1.0, "flags_flame": "00"}
        gaia_tag = {"spectraltype_espels": "G", "flags_espels_spectraltype": "1"}
        built = write_registry(
            tmp_path / "reg",
            [
                star(10.0, 5.0, simbad=True) | dwarf,  # K0V
                star(11.0, 5.0) | dwarf | gaia_tag,
                star(12.0, 5.0),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        found = [reader.lookup(str(id_)) for id_ in built.ids]
        assert all(record is not None for record in found)
        rows = [record.metadata for record in found if record is not None]
        main_sequence = bit("k-type-main-sequence")
        assert rows[0]["families"] & main_sequence
        assert rows[0]["families_estimated"] == 0
        assert rows[1]["families"] == 0
        assert rows[1]["families_estimated"] & bit("g-type-main-sequence")
        assert rows[2]["families"] == rows[2]["families_estimated"] == 0
        assert [row["spectral_type"] for row in rows] == ["K0V", None, None]

        for root, column in MASK_COLUMNS.items():
            entries = reader.metadata[column]
            assert [entry["slug"] for entry in entries] == list(TREES[root])
        listed = reader.metadata["families"]
        counts = {entry["slug"]: entry for entry in listed}
        assert counts["k-type-main-sequence"]["published"] == 1
        assert counts["g-type-main-sequence"]["estimated"] == 1
        assert counts["dwarf"]["published"] == counts["dwarf"]["estimated"] == 1
        assert counts["dwarf"]["wikidata"] == ["Q244393"]
        assert counts["red-giant"]["parents"] == ["giant"]
        assert counts["classification"]["parents"] == []
        types = {
            c["name"]: c["type"]
            for c in reader.metadata["tables"]["metadata"]["columns"]
        }
        assert types["families"] == types["families_estimated"] == "uint64"
        assert types["spectral_type"] == "string"

    def test_each_point_source_row_is_classified_once(self, tmp_path, out, monkeypatch):
        """The Metadata tiles take the masks that the interior step wrote."""
        classified = []
        real = families.masks

        def masks(rows, classes, bases=None):
            classified.append(rows.num_rows)
            return real(rows, classes, bases)

        monkeypatch.setattr(families, "masks", masks)
        built = write_registry(tmp_path / "reg", [star(10.0, 5.0), star(80.0, -30.0)])
        export_extrasolar(built.root, out, workers=1)
        assert sum(classified) == 2

    def test_the_brightest_stars_of_each_family(self, tmp_path, out, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_STARS", 5)
        typed = {"simbad_sp_type": "K0V"}
        built = write_registry(
            tmp_path / "reg",
            [
                star(10.0, 5.0, g=9.0, simbad=True, name="Faint"),
                star(100.0, -40.0, g=6.0, simbad=True, name="Bright"),
                star(200.0, 60.0, g=None) | typed,  # no magnitude
                star(300.0, -10.0, g=7.0, simbad=True),
                star(310.0, -10.0, g=7.0, simbad=True),
                star(12.0, 5.0, g=1.0),  # no published family
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        listed = json.loads((out / "v1" / "x" / FAMILIES_FILE).read_text())
        ids = built.ids
        tie = sorted(ids[3:5])
        expected = [
            {"id": ids[1], "name": "Bright"},
            {"id": tie[0], "name": f"Star {tie[0]}"},
            {"id": tie[1], "name": f"Star {tie[1]}"},
            {"id": ids[0], "name": "Faint"},
            {"id": ids[2], "name": f"Star {ids[2]}"},
        ]
        assert listed == {
            "brightest": {
                "main-sequence": expected,
                "dwarf": expected,
                "k-type-main-sequence": expected,
            }
        }

    def test_every_star_is_found_as_a_client_finds_it(self, tmp_path, out):
        stars = random_stars(150, around=(100, 20)) + random_stars(60) + _special()
        built = write_registry(tmp_path / "reg", stars)
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        meta = reader.metadata
        assert meta["registry"] == {"ingest": 1, "host": "test-host"}
        assert set(meta["tables"]) == {
            "metadata",
            "point-source",
            "binary-orbit",
            "system",
            "redshift",
            "population",
            "galaxy-group",
            "pulsar-timing",
            "x-ray-binary",
            "white-dwarf-fit",
            "extended",
            "interior",
        }
        assert meta["tables"]["point-source"]["number"] == 1
        assert meta["tables"]["metadata"]["number"] is None
        assert meta["trees"]["mw"]["range_limit_mag"] == render.RANGE_LIMIT_MAG
        assert meta["tables"]["point-source"]["distribution"] == "non-commercial"
        assert meta["tables"]["point-source"]["tiles"] > 12
        columns = meta["tables"]["point-source"]["columns"]
        assert {"name": "distance_method", "type": "dict"} in columns
        assert {"name": "distance_source", "type": "dict"} in columns
        assert (
            report["tables"]["point-source"]["files"]
            == (meta["tables"]["point-source"]["tiles"])
        )

        rendered = 0
        for id_, row in zip(built.ids, stars):
            found = reader.lookup(str(id_))
            assert found is not None and found.id == id_
            assert found.metadata["name"] == (row["_name"] or f"Star {id_}")
            point = found.rows["point-source"]
            assert point["ra"] == row["ra"] and point["dec"] == row["dec"]
            for name in ("distance", "distance_method", "distance_source"):
                assert point.get(name) == row.get(name)
            position = _expected_position(row)
            hit = reader.find_render(id_, tuple(position))
            positioned = row["parallax"] / row["parallax_error"] > 5
            seen = (
                not (row.get("ruwe") or 0) > MAX_RUWE
                or "hp_mag" in row
                or "simbad_photometry_source" in row
            )
            placed = positioned or row.get("distance") is not None
            has_mag = row.get("phot_g_mean_mag") is not None or any(
                name in row for name in ("hp_mag", "simbad_v_mag")
            )
            assert (hit is not None) == (seen and placed and has_mag), row
            if hit is None:
                continue
            rendered += 1
            name, at = hit
            node = reader.node(name)
            info = NodeInfo.of(node)
            drawn = [
                node.column(axis)[at].as_py() + c for axis, c in zip("xyz", info.centre)
            ]
            # float32 relative to the centre: steps of half · 2^-24 or finer.
            assert np.abs(np.array(drawn) - position).max() <= info.half * 2**-23
        assert rendered == report["render"]["rendered: star"] == len(stars) - 4

        assert reader.lookup(str(ids.encode(5, 1, 1234))) is None
        assert reader.lookup(str(ids.encode(0, 2, 1234))) is None
        assert reader.lookup("0" + str(built.ids[0])) is None

    def test_table_2_rows_are_found_by_the_mask(self, tmp_path, out):
        orbit = {
            "solution_id": 4338096422163308546,
            "nss_solution_type": "Orbital",
            "ra_nss": 101.25,
            "parallax_nss": 10.5,
            "period": 773.0921101652751,
            "flags": 2**57 + 64,
            "bit_index": 8191,
            "corr_vec": [0.5, float("nan"), -0.25],
            "m1": 1.25,
            "combination_method": "Orbital+M1",
            "orbit_source": "gaia-dr4",
            "masses_source": "gaia-dr4",
        }
        sb1 = {
            "nss_solution_type": "SB1",
            "corr_vec": [],
            "mass_function": [0.125, float("nan")],
            "n_significant_periods": [12, 0],
            "orbit_source": "gaia-dr4",
        }
        stars = random_stars(40, seed=21, around=(100, 20))
        built = write_registry(tmp_path / "reg", stars, orbits={3: orbit, 7: sb1})
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        entry = reader.metadata["tables"]["binary-orbit"]
        assert entry["number"] == 2 and entry["rows"] == 2
        assert entry["max_rows"] == 2 and entry["distribution"] == "non-commercial"
        assert entry["split"] == "binary-orbit/split.bin.gz"
        types = {c["name"]: c["type"] for c in entry["columns"]}
        assert types["corr_vec"] == types["mass_function"] == "float32_list"
        assert types["n_significant_periods"] == "list"
        assert types["n_significant_periods.item"] == "int32"
        assert types["flags"] == types["solution_id"] == "uint64"
        assert types["nss_solution_type"] == types["orbit_source"] == "dict"
        assert report["tables"]["binary-orbit"]["files"] == entry["tiles"] >= 12
        assert (out / "v1" / "x" / entry["split"]).exists()

        found = reader.lookup(str(built.ids[3]))
        assert found is not None and found.metadata["mask"] == 6
        row = found.rows["binary-orbit"]
        assert row["period"] == orbit["period"] and row["flags"] == orbit["flags"]
        assert row["solution_id"] == orbit["solution_id"]
        assert row["corr_vec"][0] == 0.5 and np.isnan(row["corr_vec"][1])
        assert row["m1"] == 1.25 and row["combination_method"] == "Orbital+M1"
        assert row["ra_nss"] == 101.25 and found.rows["point-source"]["ra"] != 101.25
        spectroscopic = reader.lookup(str(built.ids[7]))
        assert spectroscopic is not None
        sb1_row = spectroscopic.rows["binary-orbit"]
        assert sb1_row["corr_vec"] == []
        assert sb1_row["mass_function"][0] == 0.125
        assert np.isnan(sb1_row["mass_function"][1])
        assert sb1_row["n_significant_periods"] == [12, 0]
        plain = reader.lookup(str(built.ids[0]))
        assert plain is not None and set(plain.rows) == {"point-source"}
        assert plain.metadata["mask"] == 2

    def test_an_astrometric_orbit_gives_the_distance(self, tmp_path, out):
        stars = random_stars(30, seed=31, around=(60, -10))

        def solution(kind: str, parallax: float | None, error: float | None) -> dict:
            return {
                "nss_solution_type": kind,
                "parallax_nss": parallax,
                "parallax_nss_error": error,
                "orbit_source": "gaia-dr4",
            }

        orbits = {
            2: solution("Orbital", stars[2]["parallax"] * 1.25, 0.01),
            5: solution("AstroSpectroSB1", stars[5]["parallax"] * 0.8, 0.01),
            # No parallax of its own, or one under 5σ: the single-star one stays.
            7: solution("SB1", None, None),
            9: solution("OrbitalTargetedSearch", 0.4, 0.2),
        }
        built = write_registry(tmp_path / "reg", stars, orbits=orbits)
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert report["render"]["rendered: star"] == len(stars)
        assert report["render"]["distance from an orbit solution"] == 2
        for index, (id_, row) in enumerate(zip(built.ids, stars)):
            used = {2: orbits[2], 5: orbits[5]}.get(index, {}).get("parallax_nss")
            position = _expected_position(row, used)
            hit = reader.find_render(id_, tuple(position))
            assert hit is not None, index
            name, at = hit
            node = reader.node(name)
            info = NodeInfo.of(node)
            drawn = [node.column(a)[at].as_py() + c for a, c in zip("xyz", info.centre)]
            assert np.abs(np.array(drawn) - position).max() <= info.half * 2**-23
            parallax = float(np.float32(row["parallax"] if used is None else used))
            absolute = row["phot_g_mean_mag"] + 5 * np.log10(parallax) - 10
            assert node.column("mag")[at].as_py() == pytest.approx(absolute, abs=1e-3)
            # The record keeps Gaia's single-star parallax.
            found = reader.lookup(str(id_))
            assert found is not None
            assert found.rows["point-source"]["parallax"] == pytest.approx(
                row["parallax"], rel=1e-6
            )

    def test_tree_invariants(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(300, seed=4))
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert reader.tree["centre"] == list(render.MW.centre)
        assert NodeInfo.of(reader.node("r")).centre == render.MW.centre
        seen = 0
        stack = [("r", np.inf)]
        while stack:
            name, ceiling = stack.pop()
            node = reader.node(name)
            info = NodeInfo.of(node)
            ranges = node.numpy("range")
            assert 0 < node.rows <= render.NODE_ROWS
            assert reader.node_ids(name).size == node.rows
            assert ranges.max() == pytest.approx(info.max_range)
            assert ranges.min() == pytest.approx(info.min_range)
            assert info.max_range <= ceiling
            for axis in "xyz":
                assert np.abs(node.numpy(axis)).max() <= info.half * 1.0001
            seen += node.rows
            for k in range(8):
                if info.child_mask >> k & 1:
                    child = NodeInfo.of(reader.node(name + str(k)))
                    assert child.max_range == info.child_range[k]
                    assert child.half == info.half / 2
                    stack.append((name + str(k), info.min_range))
                else:
                    assert info.child_range[k] == 0
        assert seen == 300

    def test_aliases_collapse_and_retired_ids_have_no_row(self, tmp_path, out):
        stars = random_stars(8, seed=2)
        built = write_registry(
            tmp_path / "reg",
            stars,
            aliases=[(0, 1), (1, 2), (3, 4)],
            retired=[4, 5],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        a, b, c = built.ids[:3]
        for alias in (a, b):
            row = reader.row("metadata", alias)
            assert row is not None and row["alias_target"] == c
            found = reader.lookup(str(alias))
            assert found is not None
            assert found.id == c and found.redirected_from == alias
            assert reader.row("point-source", alias) is None
        # An alias whose chain ends at a retired ID is a 404, as the retired IDs.
        for gone in built.ids[3:6]:
            assert reader.lookup(str(gone)) is None
            assert reader.row("metadata", gone) is None
        assert reader.lookup(str(built.ids[6])) is not None

    def test_rerun_keeps_tokens_and_bytes(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(120, seed=3))
        first = export_extrasolar(built.root, out, workers=1)
        files = _files(out / "v1" / "x")
        second = export_extrasolar(built.root, out, workers=1)
        assert first["tokens"] == second["tokens"]
        again = _files(out / "v1" / "x")
        assert files.keys() == again.keys()
        for path, data in files.items():
            if path != "metadata.json":
                assert again[path] == data, path
        tokens = json.loads(again["metadata.json"])
        assert tokens["tables"]["metadata"]["token"] == first["tokens"]["metadata"]

    def test_only_the_tiles_read_every_column(self, tmp_path, out, monkeypatch):
        # A system and a nebula, so that the readers of their rows run.
        built = write_registry(
            tmp_path / "reg",
            random_stars(30, seed=15),
            systems=[Node((("star", 0, "A"), ("star", 1, "B")))],
            nebulae=[nebula(83.6, 22.0, 2000.0)],
        )
        reads = set()
        real = Registry.read_table

        def read_table(self, slug, region, columns=None):
            reads.add((slug, None if columns is None else tuple(columns)))
            return real(self, slug, region, columns)

        monkeypatch.setattr(Registry, "read_table", read_table)
        export_extrasolar(built.root, out, workers=1)
        assert reads == {
            ("metadata", ("id",)),
            ("metadata", None),
            ("point-source", ("id",)),
            ("point-source", None),
            ("point-source", tiles.FAMILY_COLUMNS),
            ("point-source", render.COLUMNS),
            ("population", tuple(population.COLUMNS)),
            ("extended", tuple(nebulae.COLUMNS)),
            ("extended", tuple(shapes.READ_COLUMNS)),
            ("metadata", ("id", *population.METADATA_COLUMNS)),
            ("metadata", ("id", *nebulae.METADATA)),
            ("binary-orbit", ("id",)),
            ("binary-orbit", None),
            ("binary-orbit", placement.ORBIT_PARALLAX_COLUMNS),
            ("pulsar-timing", placement.TIMING_COLUMNS),
            ("pulsar-timing", tiles.TIMING_DISTANCE_COLUMNS),
            *(
                (slug, ("id", *columns))
                for slug, (columns, _) in families.TABLE_RULES.items()
            ),
            ("system", ("id",)),
            ("system", None),
            ("system", tiles.NODE_COLUMNS),
            ("system", systems.READ_COLUMNS),
            ("system", census.HELD_COLUMNS),
            ("point-source", surface.COLUMNS),
            ("system", inputs.SYSTEM_COLUMNS),
            ("metadata", inputs.CLASS_COLUMNS),
            ("white-dwarf-fit", inputs.BASIS_COLUMNS),
            ("planets", radius.TRANSIT_COLUMNS),
            ("redshift", tiles.GALAXY_KIND_COLUMNS),
            *(
                (table.slug, columns)
                for table in (
                    REDSHIFT,
                    POPULATION,
                    GALAXY_GROUP,
                    PULSAR_TIMING,
                    X_RAY_BINARY,
                    WHITE_DWARF_FIT,
                    EXTENDED,
                )
                for columns in (("id",), None)
            ),
            *(
                (table.slug, census.read_columns(table))
                for table in (METADATA, *TABLES)
            ),
        }

    def test_worker_processes_give_the_same_files(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(80, seed=9))
        inline = export_extrasolar(built.root, tmp_path / "inline", workers=1)
        pooled = export_extrasolar(built.root, out, workers=2)
        assert inline["tokens"] == pooled["tokens"]


def _alone(job: tuple[Path, int]) -> tuple[int, int]:
    """The job's index and the jobs that ran beside it, itself included."""
    directory, index = job
    mark = directory / str(index)
    mark.touch()
    time.sleep(0.05)
    seen = len(list(directory.iterdir()))
    mark.unlink()
    return index, seen


class TestRowsInFlight:
    """Jobs over the row budget run one at a time and give the same files."""

    def test_heavy_jobs_run_alone_and_return_in_order(self, tmp_path, monkeypatch):
        monkeypatch.setattr(build, "ROWS_IN_FLIGHT", 8)
        jobs = [(tmp_path, index) for index in range(6)]
        found = build._run(2, _alone, jobs, "alone", [5] * len(jobs))
        assert found == [(index, 1) for index in range(6)]

    def test_light_jobs_return_in_order(self, tmp_path, monkeypatch):
        monkeypatch.setattr(build, "ROWS_IN_FLIGHT", 8)
        jobs = [(tmp_path, index) for index in range(6)]
        found = build._run(2, _alone, jobs, "light", [1] * len(jobs))
        assert [index for index, _ in found] == list(range(6))

    def test_a_tight_budget_gives_the_same_files(self, tmp_path, out, monkeypatch):
        built = write_registry(tmp_path / "reg", random_stars(80, seed=9))
        inline = tmp_path / "inline"
        export_extrasolar(built.root, inline, workers=1)
        monkeypatch.setattr(build, "ROWS_IN_FLIGHT", 1)
        export_extrasolar(built.root, out, workers=2)
        expected, found = _files(inline / "v1" / "x"), _files(out / "v1" / "x")
        assert expected.keys() == found.keys()
        for path, data in expected.items():
            if path != build.METADATA_FILE:
                assert found[path] == data, path
        metadata = [
            {**json.loads(files[build.METADATA_FILE]), "exported": None}
            for files in (expected, found)
        ]
        assert metadata[0] == metadata[1]

    def test_table_rows_are_the_rows_of_each_region(self, tmp_path):
        built = write_registry(tmp_path / "reg", random_stars(80, seed=9))
        with Registry(built.root).reader() as registry:
            rows = registry.table_rows(POINT_SOURCE.slug)
            tables = {
                region: registry.read_table(POINT_SOURCE.slug, region)
                for region in registry.table_regions(POINT_SOURCE.slug)
            }
        assert rows
        assert rows == {
            region: table.num_rows
            for region, table in tables.items()
            if table is not None
        }


class TestGalaxy:
    """A galaxy has a Metadata row and a Redshift row, and no row in the
    Milky Way tree."""

    @pytest.fixture
    def exported(self, tmp_path, out):
        built = write_registry(
            tmp_path / "reg",
            random_stars(20, seed=4),
            galaxies=[galaxy(266.4, -29.0, 8277.0, name="Milky Way", qid="Q321")],
        )
        report = export_extrasolar(built.root, out, workers=1)
        return built, ExportReader(out / "v1" / "x"), report

    def test_the_table_is_served(self, exported):
        _, reader, _ = exported
        entry = reader.metadata["tables"]["redshift"]
        assert (entry["number"], entry["rows"]) == (4, 1)
        assert (entry["split"], entry["max_rows"]) == ("redshift/split.bin.gz", 1500)
        types = {column["name"]: column["type"] for column in entry["columns"]}
        assert types["distance"] == "float64" and types["stellar_mass"] == "float32"
        assert types["morphological_type"] == types["distance_source"] == "dict"

    def test_a_client_finds_its_records(self, exported):
        built, reader, _ = exported
        found = reader.lookup(str(built.galaxies[0]))
        assert found is not None and set(found.rows) == {"redshift"}
        assert (found.metadata["name"], found.metadata["class"]) == (
            "Milky Way",
            "galaxy",
        )
        assert found.metadata["object"] and found.metadata["mask"] == 1 << 4
        # A galaxy is no star: no family, no type, no radius.
        assert (found.metadata["families"], found.metadata["families_estimated"]) == (
            0,
            0,
        )
        assert (
            found.metadata["spectral_type"] is None and found.metadata["radius"] is None
        )
        row = found.rows["redshift"]
        assert (row["ra"], row["dec"], row["distance"]) == (266.4, -29.0, 8277.0)
        assert (row["distance_method"], row["distance_source"]) == (
            "dynamical",
            "galaxy-literature",
        )
        assert row["total_mass"] is None and row["total_mass_source"] is None

    def test_it_is_not_drawn(self, exported):
        built, reader, report = exported
        assert report["render"]["rendered: star"] == 20
        assert reader_ids(reader).isdisjoint(built.galaxies)

    def test_a_registry_with_no_galaxy_has_an_empty_table(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(5, seed=4))
        export_extrasolar(built.root, out, workers=1)
        entry = ExportReader(out / "v1" / "x").metadata["tables"]["redshift"]
        assert (entry["rows"], entry["tiles"]) == (0, 12)


def reader_ids(reader: ExportReader) -> set[int]:
    """Every ID of the render tree."""
    found: set[int] = set()
    names = ["r"]
    while names:
        name = names.pop()
        found.update(reader.node_ids(name).tolist())
        mask = NodeInfo.of(reader.node(name)).child_mask
        names += [f"{name}{k}" for k in range(8) if mask >> k & 1]
    return found


class TestBrightest:
    """The brightest stars of each family, per job and merged."""

    BIT = FAMILIES.index("giant")

    def _rows(self):
        rows = pa.table(
            {"id": [6, 5, 4, 3, 2, 1], "name": ["f", "e", "d", None, "b", "a"]}
        )
        giant = families.BIT["giant"] | families.BIT["classification"]
        published = np.stack([giant, giant, giant, giant, giant, families.NONE])
        mag = np.array([np.nan, np.nan, 7.0, 7.0, 3.0, 1.0])
        distance = np.array([100.0, np.nan, 50.0, 10.0, 20.0, np.nan])
        return rows, published, mag, distance

    def test_brightest_first_then_by_id(self, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_STARS", 3)
        assert tiles.brightest(*self._rows()) == {
            self.BIT: [(3.0, 0.0, 2, "b"), (7.0, 0.0, 3, None), (7.0, 0.0, 4, "d")]
        }

    def test_a_tie_at_the_cut_goes_by_id(self, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_STARS", 2)
        assert tiles.brightest(*self._rows()) == {
            self.BIT: [(3.0, 0.0, 2, "b"), (7.0, 0.0, 3, None)]
        }

    def test_stars_without_magnitude_come_last_nearest_first(self, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_STARS", 6)
        found = tiles.brightest(*self._rows())[self.BIT]
        assert [id_ for _, _, id_, _ in found] == [2, 3, 4, 6, 5]

    def test_merged_jobs_give_the_stars_of_one_job(self, monkeypatch):
        monkeypatch.setattr(tiles, "LISTED_STARS", 4)
        rows, published, mag, distance = self._rows()

        def stars(at: slice) -> tiles.FamilyStars:
            part = rows.slice(at.start, at.stop - at.start)
            counts = np.stack([families.counts(published[at])] * 2)
            return tiles.FamilyStars(
                counts, tiles.brightest(part, published[at], mag[at], distance[at])
            )

        merged = stars(slice(0, 2)).merge(stars(slice(2, 4))).merge(stars(slice(4, 6)))
        whole = stars(slice(0, 6))
        assert merged.brightest == whole.brightest
        assert (merged.counts == whole.counts).all()


class TestHeldRows:
    """The family rows of the held stars come from their System values."""

    def test_they_read_no_member(self):
        star = {"spectral_type": "K0III", "g_mag": 7.0, "v_mag": 8.0}
        system = pa.table(
            {
                "id": [1, 2],
                "parent": pa.array([3, 3], pa.int64()),
                "point": [False, False],
                "members": pa.array([None, None], pa.list_(SYSTEM_MEMBER)),
                "star": pa.array([star, None], SYSTEM_STAR),
            }
        )
        rows = tiles.held_rows(system, tiles.FAMILY_SCHEMA.empty_table())
        assert rows["id"].to_pylist() == [1]
        assert rows["host_g_mag"].to_pylist() == [7.0]
        assert rows["host_v_mag"].to_pylist() == [8.0]


class TestSystemFamilies:
    """A node of a star system has no family. Its stars have theirs."""

    GIANT = bit("red-giant")
    RED_DWARF = bit("red-dwarf")
    G_TYPE = bit("g-type-main-sequence")

    @pytest.fixture
    def exported(self, tmp_path, out):
        giant = {"simbad_sp_type": "K0III", "simbad_otype": "RG*"}
        gaia_tag = {"spectraltype_espels": "G", "flags_espels_spectraltype": "1"}
        dwarf = {"evolstage_flame": 250, "mass_flame": 1.0, "flags_flame": "00"}
        built = write_registry(
            tmp_path / "reg",
            [
                star(10.0, 5.0) | giant | dwarf | gaia_tag,
                star(10.0, 6.0, g=9.0, simbad=True),
                star(10.1, 6.0, g=10.0) | {"simbad_sp_type": "M4V"},
                star(10.0, 7.0) | giant,
            ],
            systems=[
                Node(
                    (
                        ("held", None, "A"),
                        ("held", None, "B"),
                        ("held", None, "C"),
                        ("held", None, "D"),
                        ("held", None, "E"),
                    ),
                    point=0,
                    held={
                        "A": Held("Point A", {"spectral_type": "K0III"}, g_mag=7.0),
                        "B": Held("Point B", {"spectral_type": "M4V"}, v_mag=8.0),
                        "C": Held("Point C", {"spectral_type": "G2V"}),
                        "D": Held("Point D", {"mass": 1.0}, g_mag=6.0),
                        "E": Held("Point E", {"spectral_type": "K"}, g_mag=5.0),
                    },
                ),
                Node((("star", 1, "A"), ("star", 2, "B"))),
                Node((("held", None, "A"), ("held", None, "B")), point=3),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        return built, ExportReader(out / "v1" / "x")

    def _metadata(self, reader: ExportReader, id_: int) -> dict:
        record = reader.lookup(str(id_))
        assert record is not None
        return record.metadata

    def test_a_node_has_no_family_and_no_type(self, exported):
        built, reader = exported
        for node in built.nodes:
            row = self._metadata(reader, node)
            assert row["class"] in ("binary star", "multiple star")
            assert row["families"] == row["families_estimated"] == 0
            assert row["spectral_type"] is None

    def test_a_held_star_has_the_families_of_its_type(self, exported):
        built, reader = exported
        row = self._metadata(reader, built.held[0, "A"])
        assert row["families"] & self.GIANT
        assert row["families_estimated"] == 0
        assert row["spectral_type"] == "K0III"
        assert self._metadata(reader, built.held[0, "B"])["families"] & self.RED_DWARF

    def test_a_held_star_without_a_type_has_no_family(self, exported):
        built, reader = exported
        row = self._metadata(reader, built.held[0, "D"])
        assert row["families"] == row["families_estimated"] == 0
        assert row["spectral_type"] is None

    def test_a_letter_alone_gives_a_held_star_no_family(self, exported):
        built, reader = exported
        row = self._metadata(reader, built.held[0, "E"])
        assert row["families"] == row["families_estimated"] == 0
        assert row["spectral_type"] == "K"

    def test_a_star_with_its_own_point_keeps_its_families(self, exported):
        built, reader = exported
        assert self._metadata(reader, built.ids[1])["families"]
        row = self._metadata(reader, built.ids[2])
        assert row["families"] & self.RED_DWARF
        assert row["spectral_type"] == "M4V"

    def test_the_counts_leave_the_nodes_out(self, exported):
        _, reader = exported
        counts = {entry["slug"]: entry for entry in reader.metadata["families"]}
        assert counts["red-giant"]["published"] == 1
        assert counts["red-dwarf"]["published"] == 2
        assert counts["g-type-main-sequence"]["published"] == 1
        assert counts["g-type-main-sequence"]["estimated"] == 0

    def test_a_list_ranks_held_stars_by_their_member(self, exported):
        built, reader = exported
        lists = json.loads((reader.root / FAMILIES_FILE).read_text())["brightest"]
        assert [s["id"] for s in lists["red-giant"]] == [built.held[0, "A"]]
        assert [s["id"] for s in lists["red-dwarf"]] == [
            built.held[0, "B"],
            built.ids[2],
        ]

    def test_a_list_leaves_out_a_held_star_without_magnitude(self, exported):
        _, reader = exported
        lists = json.loads((reader.root / FAMILIES_FILE).read_text())["brightest"]
        assert "g-type-main-sequence" not in lists

    def test_a_paper_puts_the_stars_of_kepler_16_in_their_families(self, tmp_path, out):
        first, second = BINARIES["gaia", "dr3", "2133476355197071616"].stars
        built = write_registry(
            tmp_path / "reg",
            [star(289.076, 51.757)],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held(star={"spectral_type": first.spectral_type}),
                        "B": Held(star={"spectral_type": second.spectral_type}),
                    },
                )
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        a = self._metadata(reader, built.held[0, "A"])
        b = self._metadata(reader, built.held[0, "B"])
        assert a["families"] & bit("k-type-main-sequence")
        assert a["families"] & bit("main-sequence")
        assert a["families"] & bit("dwarf")
        assert not a["families"] & self.RED_DWARF
        assert b["families"] & self.RED_DWARF
        assert not b["families"] & bit("k-type-main-sequence")
        assert (a["spectral_type"], b["spectral_type"]) == ("dK", "dM")
        assert self._metadata(reader, built.nodes[0])["families"] == 0

    def test_the_build_logs_the_held_stars_it_leaves_out(self, tmp_path, out, caplog):
        held = {"A": Held(star={"spectral_type": "G2V"}), "B": Held(star={})}
        built = write_registry(
            tmp_path / "reg",
            [star(10.0, 5.0)],
            systems=[
                Node((("held", None, "A"), ("held", None, "B")), point=0, held=held)
            ],
        )
        with caplog.at_level("INFO", logger=build.__name__):
            export_extrasolar(built.root, out, workers=1)
        assert "1 held stars of a star family have no magnitude" in caplog.text


class TestChecks:
    """The export refuses, and the served export stays as it was."""

    def test_unreviewed_merges(self, tmp_path, out):
        built = write_registry(
            tmp_path / "reg", random_stars(5), aliases=[(0, 1)], reviewed=False
        )
        with pytest.raises(ExportRefused, match="reviewed"):
            export_extrasolar(built.root, out, workers=1)
        assert not (out / "v1").exists()

    def test_an_id_the_registry_lacks(self, tmp_path, out):
        stray = ids.encode(9, 1, 4321)
        built = write_registry(
            tmp_path / "reg", random_stars(5), extra_table_ids=[stray]
        )
        with pytest.raises(ExportRefused, match="not in the registry"):
            export_extrasolar(built.root, out, workers=1)
        assert not (out / "v1" / "x").exists()
        assert not (out / "v1" / ".x-staging").exists()

    @pytest.mark.parametrize(
        ("mask", "problem"),
        [
            (0, "Redshift row without the Redshift bit"),
            (None, "Redshift row with no live Metadata row"),
        ],
    )
    def test_a_galaxy_with_a_wrong_metadata_row(self, tmp_path, out, mask, problem):
        def tamper(_systems, meta):
            row = next(row for row in meta if row["class"] == "galaxy")
            if mask is None:
                meta.remove(row)
            else:
                row["mask"] = mask

        built = write_registry(
            tmp_path / "reg",
            random_stars(5),
            galaxies=[galaxy(266.4, -29.0)],
            tamper=tamper,
        )
        with pytest.raises(ExportRefused, match=problem):
            export_extrasolar(built.root, out, workers=1)
        assert not (out / "v1" / "x").exists()

    def test_the_redshift_bit_on_a_star(self, tmp_path, out):
        def tamper(_systems, meta):
            meta[0]["mask"] |= 1 << 4

        built = write_registry(tmp_path / "reg", random_stars(5), tamper=tamper)
        with pytest.raises(ExportRefused, match="Redshift bit on an ID with no"):
            export_extrasolar(built.root, out, workers=1)

    def test_a_served_id_goes_missing(self, tmp_path, out):
        stars = random_stars(40, seed=5)
        export_extrasolar(write_registry(tmp_path / "a", stars).root, out, workers=1)
        served = _files(out / "v1" / "x")
        rolled_back = write_registry(tmp_path / "b", stars, missing=[7])
        with pytest.raises(ExportRefused, match="served ID missing"):
            export_extrasolar(rolled_back.root, out, workers=1)
        assert _files(out / "v1" / "x") == served
        assert sorted(p.name for p in (out / "v1").iterdir()) == ["x"]
        assert not (out / ".build").exists()
        # Retired, the same ID may go.
        retired = write_registry(tmp_path / "c", stars, retired=[7])
        export_extrasolar(retired.root, out, workers=1)
        assert ExportReader(out / "v1" / "x").lookup(str(retired.ids[7])) is None

    def test_a_served_id_changes_its_catalogue_ids(self, tmp_path, out):
        stars = random_stars(20, seed=6)
        export_extrasolar(write_registry(tmp_path / "a", stars).root, out, workers=1)
        stars[3]["_xid"] = "999"
        with pytest.raises(ExportRefused, match="lost catalogue ids"):
            export_extrasolar(
                write_registry(tmp_path / "b", stars).root, out, workers=1
            )
        # An alias may lose its catalogue ids to its survivor.
        merged = write_registry(tmp_path / "c", stars, aliases=[(3, 4)])
        export_extrasolar(merged.root, out, workers=1)

    def test_a_wikidata_item_may_move(self, tmp_path, out):
        stars = random_stars(20, seed=6)
        stars[3]["_qid"] = "Q1"
        export_extrasolar(write_registry(tmp_path / "a", stars).root, out, workers=1)
        stars[3]["_qid"], stars[5]["_qid"] = None, "Q1"
        export_extrasolar(write_registry(tmp_path / "b", stars).root, out, workers=1)

    def test_a_failed_build_keeps_the_served_export(self, tmp_path, out, monkeypatch):
        built = write_registry(tmp_path / "reg", random_stars(30, seed=7))
        export_extrasolar(built.root, out, workers=1)
        served = _files(out / "v1" / "x")

        def broken(job):
            raise OSError("disk full")

        monkeypatch.setattr(render, "build_batch", broken)
        with pytest.raises(OSError):
            export_extrasolar(built.root, out, workers=1)
        assert _files(out / "v1" / "x") == served
        assert sorted(p.name for p in (out / "v1").iterdir()) == ["x"]
        assert sorted(p.name for p in out.iterdir()) == [".lock", "v1"]

    def test_a_stopped_swap_is_undone(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(30, seed=8))
        export_extrasolar(built.root, out, workers=1)
        (out / "v1" / "x").rename(out / "v1" / ".x-old")
        (out / "v1" / ".x-staging").mkdir()
        export_extrasolar(built.root, out, workers=1)
        removals_done(out / "v1")
        assert sorted(p.name for p in (out / "v1").iterdir()) == ["x"]

    def test_a_failed_swap_keeps_the_served_export(self, tmp_path, out, monkeypatch):
        built = write_registry(tmp_path / "reg", random_stars(30, seed=12))
        export_extrasolar(built.root, out, workers=1)
        served = _files(out / "v1" / "x")
        real = Path.rename

        def rename(self, target):
            if self.name == ".x-staging":
                raise OSError("rename failed")
            return real(self, target)

        monkeypatch.setattr(Path, "rename", rename)
        with pytest.raises(OSError, match="rename failed"):
            export_extrasolar(built.root, out, workers=1)
        assert _files(out / "v1" / "x") == served
        assert sorted(p.name for p in (out / "v1").iterdir()) == ["x"]

    def test_a_short_served_split_table_is_named(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(10, seed=13))
        export_extrasolar(built.root, out, workers=1)
        short = [Column("split", "bits", np.array([True]))]
        container.write(
            out / "v1" / "x",
            f"metadata/{tiles.SPLIT_FILE}",
            container.encode(container.KIND_SPLIT, 1, short),
        )
        with pytest.raises(container.FormatError, match="metadata/split.bin.gz"):
            export_extrasolar(built.root, out, workers=1)


class TestReplacedExport:
    """The export that a swap replaces is removed in the background, and what
    runs next does not wait for the removal or meet its tree."""

    def test_the_full_export_reads_the_new_export_past_a_removal(
        self, tmp_path, out, monkeypatch
    ):
        # A removal that never runs: the most that the next step can find.
        monkeypatch.setattr(swap, "_remove", lambda trash: None)
        stars = random_stars(20, seed=6)
        export_extrasolar(write_registry(tmp_path / "a", stars).root, out, workers=1)
        replaced = _files(out / "v1" / "x")
        stars[3]["name"] = "Renamed"
        export_extrasolar(write_registry(tmp_path / "b", stars).root, out, workers=1)
        [aside] = (out / "v1").glob(".x-old-*")
        assert _files(aside) == replaced
        new = _files(out / "v1" / "x")
        assert new != replaced
        tokens = json.loads(new["metadata.json"])["tables"]
        stamp = star_family.served_families_stamp(out)
        assert stamp is not None
        assert stamp["metadata"] == tokens["metadata"]["token"]
        assert sitemap.available_planet_pages(out).planets == []
        with build.served(out):
            assert ExportReader(out / "v1" / "x").metadata == json.loads(
                new["metadata.json"]
            )

    def test_the_next_export_removes_what_a_stopped_removal_left(
        self, tmp_path, out, monkeypatch
    ):
        built = write_registry(tmp_path / "reg", random_stars(10, seed=3))
        export_extrasolar(built.root, out, workers=1)
        with monkeypatch.context() as stopped:
            stopped.setattr(swap, "_remove", lambda trash: None)
            export_extrasolar(built.root, out, workers=1)
        [left] = (out / "v1").glob(".x-old-*")
        # Half removed.
        shutil.rmtree(left / "metadata")
        (left / "metadata.json").unlink()
        started = []
        real = swap._remove

        def remove(trash):
            started.append((trash, (out / "v1" / ".x-staging").exists()))
            real(trash)

        monkeypatch.setattr(swap, "_remove", remove)
        export_extrasolar(built.root, out, workers=1)
        # Before the build, and again for the export that this one replaced.
        assert [(left, False)] == started[:1]
        assert len(started) == 2
        removals_done(out / "v1")
        assert sorted(p.name for p in (out / "v1").iterdir()) == ["x"]
        assert ExportReader(out / "v1" / "x").lookup(str(built.ids[0])) is not None


class TestScratch:
    """The scratch of an export into the served root is on local disk, and no
    file of the export comes from it."""

    @pytest.fixture
    def local(self, tmp_path, out, monkeypatch):
        monkeypatch.setattr(build, "TILES_DIR", out)
        monkeypatch.setattr(build, "EXTRASOLAR_SCRATCH_DIR", tmp_path / "local")
        return tmp_path / "local"

    @pytest.fixture
    def used(self, monkeypatch):
        """The scratch of each region job, and whether `stale` was in it."""
        seen = []
        real = render.region_rows

        def region_rows(job):
            seen.append((job.scratch, (job.scratch / "stale").exists()))
            return real(job)

        monkeypatch.setattr(render, "region_rows", region_rows)
        return seen

    def test_the_served_root_has_its_scratch_on_local_disk(
        self, tmp_path, out, local, used, monkeypatch
    ):
        # The node files wait there for their token too.
        outs = []
        real = render.build_batch

        def build_batch(job):
            outs.append(job.out)
            return real(job)

        monkeypatch.setattr(render, "build_batch", build_batch)
        built = write_registry(tmp_path / "reg", random_stars(10))
        export_extrasolar(built.root, out, workers=1)
        assert used and all(path == local for path, _ in used)
        assert outs and all(path == tmp_path / "local-pending" for path in outs)
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            "reg",
            "space-map-extrasolar",
        ]
        assert sorted(p.name for p in out.iterdir()) == [".lock", "v1"]

    def test_another_root_keeps_its_scratch_beside_the_export(
        self, tmp_path, out, used, monkeypatch
    ):
        monkeypatch.setattr(build, "EXTRASOLAR_SCRATCH_DIR", tmp_path / "local")
        built = write_registry(tmp_path / "reg", random_stars(10))
        export_extrasolar(built.root, out, workers=1)
        assert used and all(path == out / ".build" for path, _ in used)
        assert not (tmp_path / "local").exists()
        assert sorted(p.name for p in out.iterdir()) == [".lock", "v1"]

    def test_the_files_are_those_of_a_scratch_beside_the_export(
        self, tmp_path, out, local
    ):
        built = write_registry(
            tmp_path / "reg",
            _special() + random_stars(60, seed=2),
            galaxies=[galaxy(266.4, -29.0)],
        )
        export_extrasolar(built.root, out, workers=1)
        export_extrasolar(built.root, tmp_path / "other", workers=1)
        local_files = _files(out / "v1" / "x")
        beside = _files(tmp_path / "other" / "v1" / "x")
        for files in (local_files, beside):
            metadata = json.loads(files[build.METADATA_FILE])
            files[build.METADATA_FILE] = {**metadata, "exported": None}
        assert local_files == beside

    def test_what_a_stopped_export_left_is_removed_at_the_start(
        self, tmp_path, out, local, used
    ):
        local.mkdir()
        (local / "stale").write_text("of a stopped export")
        built = write_registry(tmp_path / "reg", random_stars(10))
        export_extrasolar(built.root, out, workers=1)
        assert used and not any(stale for _, stale in used)
        assert not local.exists()

    def test_a_failed_build_removes_it(self, tmp_path, out, local, monkeypatch):
        def broken(job):
            raise OSError("disk full")

        monkeypatch.setattr(render, "build_batch", broken)
        built = write_registry(tmp_path / "reg", random_stars(30, seed=7))
        with pytest.raises(OSError, match="disk full"):
            export_extrasolar(built.root, out, workers=1)
        assert not local.exists()
        assert not (out / "v1" / ".x-staging").exists()


class TestRegistryLock:
    """The export reads one state of the registry, and no ingest changes it."""

    @pytest.fixture(autouse=True)
    def _minting_host(self, monkeypatch):
        monkeypatch.setattr(socket, "gethostname", lambda: HOST)

    def test_an_ingest_cannot_start_during_the_export(self, tmp_path, out, monkeypatch):
        built = write_registry(tmp_path / "reg", random_stars(30, seed=10))
        busy = []
        real = tiles.build_unit

        def build_unit(job):
            try:
                with Registry(built.root).writer():
                    busy.append(False)
            except RegistryBusy:
                busy.append(True)
            return real(job)

        monkeypatch.setattr(tiles, "build_unit", build_unit)
        export_extrasolar(built.root, out, workers=1)
        assert busy and all(busy)

    def test_the_export_refuses_while_an_ingest_runs(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(5))
        with (
            Registry(built.root).writer(),
            pytest.raises(ExportRefused, match="an ingest"),
        ):
            export_extrasolar(built.root, out, workers=1)
        assert not (out / "v1").exists()

    def test_no_registry(self, tmp_path, out):
        with pytest.raises(ExportRefused, match="no registry"):
            export_extrasolar(tmp_path / "none", out, workers=1)
        (tmp_path / "empty" / "registry").mkdir(parents=True)
        with pytest.raises(ExportRefused, match="no registry"):
            export_extrasolar(tmp_path / "empty", out, workers=1)

    def test_workers_read_the_tables_named_at_the_start(
        self, tmp_path, out, monkeypatch
    ):
        stars = random_stars(40, seed=11)
        built = write_registry(tmp_path / "reg", stars)
        manifest_path = built.root / "registry" / "manifest.json"
        real = build._previous

        def previous(layout):
            # The manifest on disk names table versions that have no files.
            manifest = json.loads(manifest_path.read_text())
            manifest["tables"] = {"metadata": 2, "point-source": 2}
            manifest_path.write_text(json.dumps(manifest))
            return real(layout)

        monkeypatch.setattr(build, "_previous", previous)
        report = export_extrasolar(built.root, out, workers=2)
        reader = ExportReader(out / "v1" / "x")
        assert reader.metadata["tables"]["metadata"]["rows"] == len(stars)
        assert report["render"]["rows"] == len(stars)
        assert all(reader.lookup(str(id_)) is not None for id_ in built.ids)


class TestRootCentre:
    """The root's place: the Sun is well inside a node at every depth."""

    @pytest.mark.parametrize("tree", [render.MW, galaxy_tree.TREE])
    def test_the_sun_is_a_third_of_a_node_from_each_face(self, tree):
        centre, half, levels = np.array(tree.centre), tree.half_size, tree.key_levels
        keys = render.morton_keys(tree, np.zeros(1), np.zeros(1), np.zeros(1))
        for depth in range(levels + 1):
            assert (half - np.abs(centre)).min() > 0.32 * 2 * half, depth
            if depth == levels:
                break
            # The Sun's side of the centre on each axis, and the key's digit.
            plus = centre <= 0
            digit = int(keys[0]) >> (3 * (levels - 1 - depth)) & 7
            assert digit == sum(1 << axis for axis in range(3) if plus[axis])
            half /= 2
            centre = centre + np.where(plus, half, -half)

    def test_the_root_holds_the_galaxy(self):
        assert np.abs(render.MW.centre).max() + 50_000 < render.MW.half_size


class TestRenderScratch:
    """The scratch files between the steps of the render build."""

    def test_batch_files_hold_no_octree_key(self, tmp_path, out, monkeypatch):
        built = write_registry(tmp_path / "reg", random_stars(60, seed=14))
        members: set[str] = set()
        real = render.build_batch

        def build_batch(job):
            batch = render.batch_file(job.scratch, job.batch, 0).parent
            for path in batch.glob("*.npz"):
                with np.load(path) as part:
                    members.update(part.files)
            return real(job)

        monkeypatch.setattr(render, "build_batch", build_batch)
        export_extrasolar(built.root, out, workers=1)
        assert "id" in members and "node" in members
        assert "key" not in members

    def test_build_batch_closes_its_pieces(self, tmp_path, monkeypatch):
        scratch = tmp_path / "scratch"
        regions = 40
        for region in range(regions):
            for name, dtype in render.ROW_ARRAYS.items():
                path = render.scratch_file(scratch, region, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                np.save(path, np.full(1, region + 1, dtype))
            np.save(render.scratch_file(scratch, region, "node"), np.zeros(1, np.int32))
            render.split_region(
                render.SplitJob(scratch, region, (0, 1), render.MW.arrays)
            )
        open_files = []
        real = render.node_payloads

        def node_payloads(tree, node, rows, names):
            open_files.append(len(os.listdir("/proc/self/fd")))
            return real(tree, node, rows, names)

        monkeypatch.setattr(render, "node_payloads", node_payloads)
        node = render.Node("r", 0, (0.0, 0.0, 0.0), render.MW.half_size, rows=regions)
        before = len(os.listdir("/proc/self/fd"))
        render.build_batch(
            render.BatchJob(render.MW, scratch, 0, tmp_path / "out", 0, (node,))
        )
        assert open_files and max(open_files) <= before


def _point_rows(rows: list[dict], orbits: pa.Table | None = None) -> pa.Table:
    table = pa.Table.from_pylist(
        [row | {"id": k} for k, row in enumerate(rows, 1)], schema=POINT_SOURCE.schema
    )
    return placement.with_orbit_parallax(table.select(list(render.COLUMNS)), orbits)


def _distances(rows: dict[str, np.ndarray]) -> dict[int, float]:
    d = np.sqrt(rows["x"] ** 2 + rows["y"] ** 2 + rows["z"] ** 2)
    return dict(zip(rows["id"].tolist(), d.tolist()))


class TestRenderRows:
    """How a Point source row is placed, and its magnitude and colour."""

    def test_the_trusted_parallax_comes_before_the_group(self):
        rows, counts = render.render_rows(
            _point_rows(
                [
                    star(10.0, 5.0, 20.0, distance=900.0),
                    star(11.0, 5.0, 2.0, snr=3, distance=800.0),
                    star(12.0, 5.0, 2.0, snr=3),
                ]
            )
        )
        assert _distances(rows) == pytest.approx({1: 50.0, 2: 800.0})
        assert counts["placed by parallax"] == 1
        assert counts["placed by hunt-reffert-2024"] == 1
        assert counts["dropped: no distance, gaia-dr4 astrometry"] == 1
        assert counts["rendered: star"] == 2

    def test_the_system_comes_before_the_parallax(self):
        system = {
            "distance_source": "star-systems",
            "distance_method": "system-parallax",
        }
        rows, counts = render.render_rows(
            _point_rows(
                [star(10.0, 5.0, 20.0, distance=51.0) | system, star(11.0, 5.0, 20.0)]
            )
        )
        assert _distances(rows) == pytest.approx({1: 51.0, 2: 50.0})
        assert counts["placed by star-systems"] == 1
        assert counts["placed by parallax"] == 1

    def test_a_distance_from_a_paper_comes_before_the_parallax(self):
        paper = {"distance_source": "literature", "distance_method": "expansion"}
        rows, counts = render.render_rows(
            _point_rows(
                [
                    {**star(10.0, 5.0, 20.0, distance=2350.0), **paper},
                    star(11.0, 5.0, 20.0, distance=900.0),
                ]
            )
        )
        assert _distances(rows) == pytest.approx({1: 2350.0, 2: 50.0})
        assert counts["placed by literature"] == 1
        assert counts["placed by parallax"] == 1

    def test_a_flagged_row_needs_a_match_and_prefers_the_group(self):
        rows, counts = render.render_rows(
            _point_rows(
                [
                    star(10.0, 5.0, 20.0, flagged=True, simbad=True, distance=300.0),
                    star(11.0, 5.0, 20.0, flagged=True, simbad=True),
                    star(12.0, 5.0, 20.0, flagged=True, hipparcos=True),
                    star(13.0, 5.0, 20.0, flagged=True, distance=300.0),
                    star(14.0, 5.0, 2.0, snr=3, flagged=True, simbad=True),
                ]
            )
        )
        assert _distances(rows) == pytest.approx({1: 300.0, 2: 50.0, 3: 50.0})
        assert counts["placed by hunt-reffert-2024"] == 1
        assert counts[f"placed by {render.SUSPECT_PARALLAX}"] == 2
        assert counts["flagged as spurious, kept for a SIMBAD match"] == 2
        assert counts["flagged as spurious, kept for a Hipparcos match"] == 1
        assert (
            counts["dropped: flagged as spurious, no Hipparcos, SIMBAD or planet match"]
            == 1
        )
        assert counts["dropped: no distance, gaia-dr4 astrometry"] == 1

    def test_the_dr4_cut_rates_only_gaia_astrometry(self):
        failing = {"ruwe": 2 * MAX_RUWE, "unreliable_astrometry": True}
        rows, counts = render.render_rows(
            _point_rows(
                [
                    # Hipparcos astrometry, with the values of a failing Gaia row.
                    star(10.0, 5.0, 20.0, gaia=False, distance=900.0) | failing,
                    star(11.0, 5.0, 20.0) | failing,
                ]
            )
        )
        assert _distances(rows) == pytest.approx({1: 50.0})
        assert counts["placed by parallax"] == 1
        assert (
            counts["dropped: flagged as spurious, no Hipparcos, SIMBAD or planet match"]
            == 1
        )

    def test_a_distance_from_a_paper_places_a_flagged_star(self):
        paper = {"distance_source": "literature", "distance_method": "expansion"}
        flagged = star(10.0, 5.0, 2.0, snr=3, flagged=True, distance=2350.0)
        rows, counts = render.render_rows(_point_rows([flagged | paper]))
        assert _distances(rows) == pytest.approx({1: 2350.0})
        assert counts["placed by literature"] == 1
        assert counts["flagged as spurious, kept for a literature distance"] == 1
        assert (
            counts["dropped: flagged as spurious, no Hipparcos, SIMBAD or planet match"]
            == 0
        )

    def test_an_orbit_parallax_stands_for_the_parallax_only(self):
        orbits = pa.table(
            {
                "id": pa.array([1, 2, 3, 4], pa.int64()),
                "nss_solution_type": ["Orbital"] * 4,
                "parallax_nss": pa.array([25.0] * 4, pa.float32()),
                "parallax_nss_error": pa.array([0.1] * 4, pa.float32()),
            }
        )
        rows, counts = render.render_rows(
            _point_rows(
                [
                    star(10.0, 5.0, 20.0),
                    star(11.0, 5.0, 20.0, flagged=True, simbad=True),
                    star(12.0, 5.0, 20.0, flagged=True, simbad=True, distance=300.0),
                    # The single-star parallax decides whether a parallax holds.
                    star(13.0, 5.0, 2.0, snr=3),
                ],
                orbits,
            )
        )
        assert _distances(rows) == pytest.approx({1: 40.0, 2: 40.0, 3: 300.0})
        assert counts["distance from an orbit solution"] == 2
        assert counts["dropped: no distance, gaia-dr4 astrometry"] == 1

    def test_the_absolute_magnitude_takes_the_distance_used(self):
        rows, _ = render.render_rows(
            _point_rows(
                [
                    star(10.0, 5.0, 20.0, g=8.0, flagged=True, simbad=True),
                    star(11.0, 5.0, 2.0, g=8.0, snr=3, distance=800.0),
                ]
            )
        )
        expected = 8.0 - 5 * np.log10([50.0, 800.0]) + 5
        assert rows["mag"] == pytest.approx(expected, abs=render.MAG_STEP)
        assert rows["range"] == pytest.approx(render.visibility_range(rows["mag"]))

    def test_magnitude_and_colour_from_simbad(self):
        rows, counts = render.render_rows(
            _point_rows(
                [
                    star(10.0, 5.0, 20.0, g=7.0, gaia=False, simbad=True),
                    star(11.0, 5.0, 20.0, g=None, simbad=True),
                ]
            )
        )
        estimate = g_estimate(np.array([8.4]), np.array([0.6]), np.array([np.nan]))
        apparent = rows["mag"] + 5 * np.log10(50.0) - 5
        assert apparent == pytest.approx([7.0, estimate[0]], abs=render.MAG_STEP)
        # B - V gives no colour.
        assert np.isnan(rows["colour"]).all()
        assert counts["SIMBAD G"] == 1
        assert counts["G estimated from SIMBAD V and B - V"] == 1

    def test_simbad_astrometry_moves_from_j2000(self):
        row = star(10.0, 5.0, 20.0, gaia=False, simbad=True)
        rows, counts = render.render_rows(_point_rows([row]))
        ra, dec = propagate(
            np.array([10.0]),
            np.array([5.0]),
            np.array([100.0]),
            np.array([-50.0]),
            render.EPOCH - 2000,
        )
        ra, dec = np.radians(ra[0]), np.radians(dec[0])
        direction = [np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)]
        drawn = np.array([rows[axis][0] for axis in "xyz"]) / 50.0
        assert drawn == pytest.approx(direction, abs=1e-12)
        assert counts[f"moved to J{render.EPOCH}"] == 1


class TestRadius:
    """Every star's Metadata row carries the one radius that a client draws."""

    @pytest.fixture
    def exported(self, tmp_path, out):
        built = write_registry(
            tmp_path / "reg",
            [
                star(20.0, 5.0) | {"radius_flame": 2.0, "radius_gspphot": 2.2},
                star(20.0, 6.0)
                | {
                    "radius_flame": 1.4,
                    "host_radius": 0.3,
                    "host_radius_source": "exoplanet-eu",
                },
                star(20.0, 7.0) | {"radius_literature": 1.5, "radius_flame": 9.0},
            ],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=2,
                    held={
                        "A": Held(
                            "Point A",
                            {"spectral_type": "G2V", "dominant": True},
                            v_mag=4.0,
                        ),
                        "B": Held(
                            "Point B",
                            {
                                "radius": 0.4,
                                "radius_source": "open-exoplanet-catalogue",
                                "host_radius": 0.4,
                                "host_radius_source": "open-exoplanet-catalogue",
                            },
                            v_mag=9.0,
                        ),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        return built, ExportReader(out / "v1" / "x")

    def _radius(self, reader: ExportReader, id_: int) -> tuple:
        record = reader.lookup(str(id_))
        assert record is not None
        return record.metadata["radius"], record.metadata["radius_source"]

    def test_flame_for_a_plain_star(self, exported):
        built, reader = exported
        assert self._radius(reader, built.ids[0]) == (2.0, "gaia-dr4-flame")

    def test_a_planet_catalogue_before_gaia(self, exported):
        built, reader = exported
        size, source = self._radius(reader, built.ids[1])
        assert (size, source) == (pytest.approx(0.3), "exoplanet-eu")

    def test_a_transit_host_keeps_its_catalogue_radius(self, tmp_path, out):
        """HD 189733: the archive's 0.75 R☉, not 0.80 R☉ from a paper."""
        host = {
            "radius_literature": 0.8,
            "host_radius": 0.75,
            "host_radius_source": "nasa-exoplanet-archive",
        }
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | host, star(20.0, 6.0) | host],
            planets=[
                planet(0, 1, transits=True, transit_source="nasa-exoplanet-archive"),
                planet(1, 1, transits=False, transit_source="nasa-exoplanet-archive"),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        size, source = self._radius(reader, built.ids[0])
        assert (size, source) == (pytest.approx(0.75), "nasa-exoplanet-archive")
        size, source = self._radius(reader, built.ids[1])
        assert (size, source) == (pytest.approx(0.8), "literature")

    def test_the_lineup_cites_the_paper_of_a_held_star(self, tmp_path, out):
        """A held star's paper radius cites its pair's paper, which its System
        row cites first, as the served tiles give it."""
        paper = [{"source": "literature", "reference": "doyle_2011"}]
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0)],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held(
                            "Point A",
                            {
                                "radius": 0.65,
                                "radius_source": "literature",
                                "references": paper,
                            },
                            v_mag=4.0,
                        ),
                        "B": Held("Point B", {"spectral_type": "M2V"}, v_mag=9.0),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        a = built.held[0, "A"]
        metadata = reader.rows(
            METADATA.slug, [a], ["cross_ids", "radius", "radius_source"]
        )
        assert star_lineup._works(reader, metadata) == {
            a: binaries.REFERENCES["doyle_2011"]
        }

    def test_a_point_gives_its_measurement_to_its_dominant_star(self, exported):
        built, reader = exported
        assert self._radius(reader, built.ids[2]) == (None, None)
        assert self._radius(reader, built.held[0, "A"]) == (1.5, "literature")
        size, source = self._radius(reader, built.held[0, "B"])
        assert (size, source) == (pytest.approx(0.4), "open-exoplanet-catalogue")

    def test_a_point_that_stands_for_a_held_star_has_none(self, tmp_path, out):
        """Its dominant held star's paper, not the point's Gaia radius, sizes
        it."""
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | {"radius_flame": 2.0}],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held(
                            "Point A",
                            {
                                "dominant": True,
                                "radius": 1.0,
                                "radius_source": "literature",
                            },
                            v_mag=4.0,
                        ),
                        "B": Held("Point B", {"mass": 0.2}, v_mag=9.0),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, built.ids[0]) == (None, None)
        assert self._radius(reader, built.held[0, "A"]) == (1.0, "literature")

    def test_a_dominant_held_star_takes_the_gaia_radius_of_its_point(
        self, tmp_path, out
    ):
        """Mu Centauri: with no paper of its own, the star that a point
        stands for draws at the point's FLAME radius."""
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | {"radius_flame": 2.0}],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held("Point A", {"dominant": True}, v_mag=4.0),
                        "B": Held("Point B", {"mass": 0.2}, v_mag=9.0),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, built.ids[0]) == (None, None)
        assert self._radius(reader, built.held[0, "A"]) == (2.0, "gaia-dr4-flame")
        assert self._radius(reader, built.held[0, "B"]) == (None, None)

    def test_a_point_of_entries_keeps_its_radius(self, tmp_path, out):
        """Megrez: a point whose members are entries only draws at its own
        radius, as no held star can take it."""
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | {"radius_flame": 2.0}],
            systems=[Node((("entry", None, "A"), ("entry", None, "B")), point=0)],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, built.ids[0]) == (2.0, "gaia-dr4-flame")

    def test_a_measurement_that_no_held_star_takes_stays(self, tmp_path, out):
        """Capella: neither held star dominates the point's light, so the
        point keeps its measured radius and the held stars have none."""
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | {"radius_literature": 12.0, "radius_flame": 9.0}],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held("Point A", {"dominant": False}, v_mag=0.9),
                        "B": Held("Point B", {"dominant": False}, v_mag=1.0),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, built.ids[0]) == (12.0, "literature")
        assert self._radius(reader, built.held[0, "A"]) == (None, None)
        point_id = built.ids[0]
        drawable = star_lineup.drawable_star_radii(reader, [point_id])
        assert drawable == {point_id: pytest.approx(12.0 * SOLAR_RADIUS_KM, rel=1e-3)}

    def test_a_compact_point_gives_no_gaia_radius(self, tmp_path, out):
        """A white dwarf that its point's SIMBAD type names, though its own
        System row has no type: Gaia's fit is not of it."""
        built = write_registry(
            tmp_path / "reg",
            [star(20.0, 5.0) | {"radius_flame": 1.2, "simbad_otype": "WD*"}],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held("Point A", {"dominant": True}, v_mag=4.0),
                        "B": Held("Point B", {"mass": 0.2}, v_mag=9.0),
                    },
                ),
            ],
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, built.held[0, "A"]) == (None, None)

    def test_the_gaia_radius_of_a_point_in_another_region(self, tmp_path, out):
        point = star(20.0, 5.0) | {"radius_flame": 2.0, "_minted_at": (200.0, -40.0)}
        built = write_registry(
            tmp_path / "reg",
            [point, star(20.0, 6.0)],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held("Point A", {"dominant": True}, v_mag=4.0),
                        "B": Held("Point B", {"mass": 0.2}, v_mag=9.0),
                    },
                ),
            ],
        )
        a = built.held[0, "A"]
        regions = sky.region_of(np.array([built.ids[0], a]) & ids.CELL_MASK)
        assert regions[0] != regions[1]
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, a) == (2.0, "gaia-dr4-flame")
        assert self._radius(reader, built.ids[0]) == (None, None)

    def test_the_measurement_of_a_point_in_another_region(self, tmp_path, out):
        """The point's ID was minted far from its position, where its held
        star's ID is: the tiles of the held star still read the point."""
        point = star(20.0, 5.0) | {
            "radius_literature": 1.5,
            "_minted_at": (200.0, -40.0),
        }
        built = write_registry(
            tmp_path / "reg",
            [point, star(20.0, 6.0)],
            systems=[
                Node(
                    (("held", None, "A"), ("held", None, "B")),
                    point=0,
                    held={
                        "A": Held("Point A", {"dominant": True}, v_mag=4.0),
                        "B": Held("Point B", {"mass": 0.2}, v_mag=9.0),
                    },
                ),
            ],
        )
        a = built.held[0, "A"]
        regions = sky.region_of(np.array([built.ids[0], a]) & ids.CELL_MASK)
        assert regions[0] != regions[1]
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        assert self._radius(reader, a) == (1.5, "literature")
        assert self._radius(reader, built.ids[0]) == (None, None)
        # The point stands for A, with the point's colour.
        point_id = built.ids[0]
        drawable = star_lineup.drawable_star_radii(reader, [point_id, a])
        assert drawable == {point_id: 1040000.0}
