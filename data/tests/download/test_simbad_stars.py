"""Tests for the SIMBAD star list and the Gaia rows of its named stars."""

import csv
import json
import logging
import os
import re

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.download.downloader import DownloadError, DownloadSkipped
from space_map_data.download.providers.exoplanets import tap
from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_dr3,
    gaia_named,
    gaia_tap,
    iau_names,
    simbad_stars,
)
from space_map_data.download.providers.stars.gaia_named import (
    GaiaNamedStarsDownloader,
)
from space_map_data.download.providers.stars.simbad_stars import (
    SimbadStarsDownloader,
    iau_identifiers,
    simbad_bayer,
    star_types,
)
from tests.download.test_gaia_tap import Jobs

OTYPEDEF = (
    "otype,path,label\n"
    '"*","*","Star"\n'
    '"**","* > **","**"\n'
    '"Pl","* > Pl","Planet"\n'
    '"PN","* > Ev* > PN","PlanetaryNeb"\n'
    '"G","G","Galaxy"\n'
)
# The fake SIMBAD: oid → (main_id, otype, nbref, identifiers).
OBJECTS = {
    1: ("* alf Ori", "*", 900, ["* alf Ori", "HIP 27989", "Gaia DR3 11"]),
    2: ("HD 123", "*", 25, ["HD 123", "Gaia DR3 12"]),
    3: ("HD 456", "*", 3, ["HD 456"]),
    4: ("* kap CrA", "**", 4, ["* kap CrA"]),
    5: ("* kap01 CrA", "*", 15, ["* kap01 CrA"]),
    6: ("TYC 1-2-3", "*", 2, ["TYC 1-2-3"]),
    7: ("NAME Dilmun", "*", 8, ["NAME Dilmun", "Gaia DR3 17"]),
    8: ("HD 789", "*", 1, ["HD 789"]),
    9: ("HD 321", "*", 2, ["HD 321", "HIP 59273", "Gaia DR3 19"]),
}
# (parent, child)
LINKS = [(4, 5), (4, 6), (1, 99)]


class FakeSimbad:
    """Answers the queries of the provider from OBJECTS and LINKS."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def rows(self, client, url, query, *, max_rows=None):
        self.queries.append(query)
        assert max_rows == simbad_stars.MAX_ROWS
        if "nbref >=" in query:
            found = [o for o, v in OBJECTS.items() if v[2] >= 20 and v[1] != "Pl"]
        else:
            match = re.search(r"like '([^%]*)%'", query)
            assert match is not None
            prefix = match[1]
            found = [
                o for o, v in OBJECTS.items() if any(i.startswith(prefix) for i in v[3])
            ]
        return ["oid"], [[str(o)] for o in found]

    def join(self, client, url, query, column, datatype, values, chunk):
        self.queries.append(query)
        if not values:
            raise DownloadError(f"No {column} to send to {url}")
        if "i.id = s.name" in query:
            found = []
            for value in values:
                for oid, (_, _, _, ids) in OBJECTS.items():
                    if value in ids:
                        found.append([value, str(oid)])
            return ["name", "oidref"], found
        if "h.parent = s.oid" in query:
            rows = [[str(p), str(c)] for p, c in LINKS if p in values and c in OBJECTS]
            return ["parent", "child"], rows
        if "h.child = s.oid" in query:
            rows = [[str(c), str(p)] for p, c in LINKS if c in values]
            return ["child", "parent"], rows
        if "from TAP_UPLOAD.sent as s join basic" in query:
            header = ["oid", "main_id", "otype", "nbref"]
            return header, [
                [str(v), OBJECTS[v][0], OBJECTS[v][1], str(OBJECTS[v][2])]
                for v in values
            ]
        if "allfluxes" in query:
            return ["oidref", "B", "V", "G"], [["1", "2.27", "0.42", ""]]
        assert "join ident" in query
        return ["oidref", "id"], [
            [str(v), i]
            for v in values
            for i in OBJECTS[v][3]
            if i.startswith(simbad_stars.IDENTIFIERS)
        ]


def _rows(path):
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture
def fake(tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(
        json.dumps(
            [
                {iau_names.NAME_COLUMN: "Betelgeuse", "HIP": "27989"},
                {
                    iau_names.NAME_COLUMN: "Dilmun",
                    "Designation": "WASP-121",
                    "Simbad spelling": "Dilmun",
                    "HIP": "",
                },
                {iau_names.NAME_COLUMN: "Hidden", "Designation": "HD 789", "HIP": ""},
                {iau_names.NAME_COLUMN: "Nowhere", "Designation": "-", "HIP": ""},
            ]
        )
    )
    monkeypatch.setattr(simbad_stars, "NAMES_FILE", names)
    monkeypatch.setattr(SimbadStarsDownloader, "inputs", (names,))
    monkeypatch.setattr(simbad_stars, "OUT_DIR", tmp_path / "simbad")
    monkeypatch.setattr(simbad_stars, "MIN_REFERENCES", 20)
    monkeypatch.setattr(
        simbad_stars, "no_solution_identifiers", lambda: ["HIP 59273", "HIP 3"]
    )
    simbad = FakeSimbad()
    monkeypatch.setattr(simbad_stars, "tap_rows", simbad.rows)
    monkeypatch.setattr(simbad_stars, "tap_join", simbad.join)
    monkeypatch.setattr(simbad_stars, "tap_sync", lambda *a, **k: OTYPEDEF)
    return simbad


class TestSelection:
    """The star types and the identifiers of an IAU name."""

    def test_star_types_leave_out_planets_and_nebulae(self):
        assert star_types(OTYPEDEF) == ["*", "**"]

    def test_a_tree_without_stars_fails(self):
        with pytest.raises(DownloadError, match="no node"):
            star_types('otype,path\n"G","G"\n')

    def test_iau_identifiers_in_order(self):
        entry = {"Simbad spelling": "Dilmun", "Designation": "WASP-121", "HIP": "7"}
        assert iau_identifiers(entry) == ["NAME Dilmun", "WASP-121", "HIP 7"]
        assert iau_identifiers({"Designation": "-", "HIP": ""}) == []
        entry = {
            "Simbad spelling": "Siwarha",
            "Designation": "-",
            "Bayer ID": "α Ori B",
        }
        assert iau_identifiers(entry) == ["NAME Siwarha", "* alf Ori B"]

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("τ2 Aqr", "* tau02 Aqr"),
            ("ζ Psc B", "* zet Psc B"),
            ("µ Leo", "* mu. Leo"),
            ("88 Psc", "* 88 Psc"),
            ("HIP 91014", "HIP 91014"),
        ],
    )
    def test_bayer_ids_as_simbad_writes_them(self, text, expected):
        assert simbad_bayer(text) == expected


class TestSimbadStarsDownloader:
    """The list, its components and the files it writes."""

    def test_writes_the_list(self, fake):
        SimbadStarsDownloader(httpx.Client()).download()
        out = simbad_stars.OUT_DIR
        basic = [int(row["oid"]) for row in _rows(out / simbad_stars.BASIC_FILE)]
        # 1 and 2 by references, 1, 4, 5 and 7 by identifier, 8 by an IAU
        # name, 9 by a Hipparcos entry, 6 as a component of 4. 3 is not well
        # known.
        assert basic == [1, 2, 4, 5, 6, 7, 8, 9]
        ident = _rows(out / simbad_stars.IDENT_FILE)
        assert {"oidref": "1", "id": "Gaia DR3 11"} in ident
        assert all(row["id"] != "TYC 1-2-3" for row in ident)
        links = _rows(out / simbad_stars.LINKS_FILE)
        assert {(row["child"], row["parent"]) for row in links} == {
            ("5", "4"),
            ("6", "4"),
        }
        assert _rows(out / simbad_stars.IAU_FILE) == [
            {"name": "Betelgeuse", "identifier": "HIP 27989", "oid": "1"},
            {"name": "Dilmun", "identifier": "NAME Dilmun", "oid": "7"},
            {"name": "Hidden", "identifier": "HD 789", "oid": "8"},
            {"name": "Nowhere", "identifier": "", "oid": ""},
        ]
        meta = json.loads((out / "metadata.json").read_text())
        assert meta["complete"] and meta["record_count"] == 8
        assert (meta["counts"]["iau"], meta["counts"]["components"]) == (1, 1)
        assert meta["counts"]["no_solution"] == 1
        assert (meta["iau_resolved"], meta["no_solution_resolved"]) == (3, 1)

    def test_two_no_solution_entries_of_one_object_both_resolve(
        self, fake, monkeypatch, caplog
    ):
        monkeypatch.setitem(
            OBJECTS, 9, ("HD 321", "*", 2, ["HD 321", "HIP 59273", "HIP 59274"])
        )
        monkeypatch.setattr(
            simbad_stars,
            "no_solution_identifiers",
            lambda: ["HIP 59273", "HIP 59274", "HIP 3"],
        )
        with caplog.at_level(logging.WARNING):
            found = SimbadStarsDownloader(httpx.Client())._resolve_no_solution()
        assert found == {9}
        assert "SIMBAD does not know HIP 3" in caplog.text
        assert "HIP 5927" not in caplog.text

    def test_no_solution_entries_are_in_1997_and_not_in_2007(
        self, tmp_path, monkeypatch
    ):
        numbers = {"1997.dat": {5, 6, 7}, "2007.dat": {5, 7}}
        files = {name: tmp_path / name for name in numbers}
        monkeypatch.setattr(simbad_stars, "HIP_1997_FILE", files["1997.dat"])
        monkeypatch.setattr(simbad_stars, "HIP_2007_FILE", files["2007.dat"])
        monkeypatch.setattr(
            simbad_stars, "_hip_numbers", lambda path: numbers[path.name]
        )
        assert simbad_stars.no_solution_identifiers() == ["HIP 6"]

    def test_a_cluster_gives_no_components(self, fake, monkeypatch):
        monkeypatch.setattr(simbad_stars, "MAX_CHILDREN", 1)
        SimbadStarsDownloader(httpx.Client()).download()
        basic = _rows(simbad_stars.OUT_DIR / simbad_stars.BASIC_FILE)
        assert "6" not in {row["oid"] for row in basic}

    def test_a_level_that_adds_nothing_ends_the_walk(self, fake, monkeypatch):
        monkeypatch.setattr(simbad_stars, "MAX_CHILDREN", 1)
        SimbadStarsDownloader(httpx.Client()).download()
        assert sum("h.parent = s.oid" in query for query in fake.queries) == 1

    def test_missing_names_fail(self, fake):
        simbad_stars.NAMES_FILE.unlink()
        with pytest.raises(DownloadError, match="run its provider first"):
            SimbadStarsDownloader(httpx.Client()).download()


class TestTapRowLimit:
    """A query with a row limit sends it and refuses a full answer."""

    def test_limit_is_sent_and_a_full_answer_fails(self):
        sent = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request.content)
            return httpx.Response(200, text="oid\n1\n2\n")

        client = httpx.Client(transport=httpx.MockTransport(handler))
        assert tap.tap_rows(client, "https://tap", "q", max_rows=3)[1] == [
            ["1"],
            ["2"],
        ]
        assert b"MAXREC=3" in sent[0]
        with pytest.raises(DownloadError, match="reached 2 rows"):
            tap.tap_rows(client, "https://tap", "q", max_rows=2)


GAIA_COLUMNS = [{"name": name, "datatype": "float64"} for name in gaia_dr3.COLUMNS] + [
    {"name": "source_id", "datatype": "int64"}
]
DR4_NAMES = (*gaia_named.DR4_SOURCE_COLUMNS, *gaia_named.DR4_FLAG_COLUMNS)
DR4_STRINGS = {n for n in DR4_NAMES if n.endswith("_origin")} | {"phot_variable_flag"}
DR4_COLUMNS = [
    {
        "name": name,
        "datatype": "int64"
        if name == "source_id"
        else "string"
        if name in DR4_STRINGS
        else "float64",
    }
    for name in DR4_NAMES
]
# The archive's rows without a 5σ parallax, by source_id.
ARCHIVE = {11: "1.5", 17: ""}
FIDELITY = {11: "0.2,-1.0"}
# Probable DR3 -> DR4 pairs: 11 matches 111 for sure; 12 has two DR4
# matches; 117 has a second DR3 match, 18.
PAIRS = [(11, 111), (12, 112), (12, 113), (17, 117), (18, 117)]
DR4_ARCHIVE = {111: "2.0"}


def csv_rows(header: list[str], found: list[dict[str, str]]) -> str:
    lines = [",".join(values.get(name, "") for name in header) for values in found]
    return "\n".join([",".join(header), *lines]) + "\n"


class TestGaiaNamedStarsDownloader:
    """The Gaia rows of the listed stars that the bulk downloads leave out."""

    @pytest.fixture
    def downloader(self, tmp_path, monkeypatch):
        ident = tmp_path / "ident.csv"
        ident.write_text(
            "oidref,id\n1,Gaia DR3 11\n2,Gaia DR3 12\n7,Gaia DR3 17\n1,HIP 27989\n"
        )
        dr4_columns = tmp_path / "dr4_columns.json"
        dr4_columns.write_text(json.dumps(DR4_COLUMNS))
        monkeypatch.setattr(gaia_named, "IDENT_FILE", ident)
        monkeypatch.setattr(gaia_named, "DR4_COLUMNS_FILE", dr4_columns)
        monkeypatch.setattr(GaiaNamedStarsDownloader, "inputs", (ident, dr4_columns))
        monkeypatch.setattr(gaia_named, "OUT_DIR", tmp_path / "named")
        monkeypatch.setattr(gaia_bulk, "OUT_DIR", tmp_path)
        self.asked: list[list[int]] = []
        self.cut = False

        def handler(request: httpx.Request) -> httpx.Response:
            body = request.content
            ids = [int(i) for i in re.findall(rb"<TD>(\d+)</TD>", body)]
            self.asked.append(ids)
            if b"on n.dr3_source_id = u.source_id" in body:
                lines = [f"{d3},{d4}\n" for d3, d4 in PAIRS if d3 in ids]
                if self.cut:
                    # A cut answer that holds one of the two pairs of 12.
                    self.cut, lines = False, [x for x in lines if x != "12,113\n"]
                return httpx.Response(
                    200, text="source_id,dr4_source_id\n" + "".join(lines)
                )
            if b"on n.source_id = u.source_id" in body:
                lines = [f"{d4},{d3}\n" for d3, d4 in PAIRS if d4 in ids]
                return httpx.Response(
                    200, text="source_id,dr3_source_id\n" + "".join(lines)
                )
            assert b"parallax_over_error is null" in body
            assert b"gaiadr4.all_source_flags" in body
            found = [
                {"source_id": str(i), "parallax": DR4_ARCHIVE[i]}
                for i in ids
                if i in DR4_ARCHIVE
            ]
            return httpx.Response(200, text=csv_rows(list(DR4_NAMES), found))

        client = httpx.Client(transport=httpx.MockTransport(Jobs(handler)))
        return GaiaNamedStarsDownloader(client)

    def test_skips_before_the_dr4_gaia_source_download(self, downloader):
        gaia_named.DR4_COLUMNS_FILE.unlink()
        with pytest.raises(DownloadSkipped, match="run gaia_source by hand"):
            downloader.download()
        assert self.asked == []

    def test_writes_the_dr4_rows_of_certain_matches(self, downloader):
        downloader.download()
        rows = pq.read_table(gaia_named.OUT_DIR / gaia_named.DR4_FILE)
        found = rows.select(["source_id", "dr3_source_id", "parallax"]).to_pylist()
        assert found == [{"source_id": 111, "dr3_source_id": 11, "parallax": 2.0}]
        assert rows.schema.field("astrometry_origin").type == pa.string()
        meta = json.loads(downloader.metadata_file.read_text())
        assert (meta["ids_sent"], meta["certain_dr4_matches"]) == (3, 1)
        assert meta["dr4_rows"] == 1
        # A complete answer is not asked again.
        assert self.asked == [[11, 12, 17], [111, 112, 113, 117], [111]]

    def test_a_missing_column_forces_a_run(self, downloader):
        downloader.download()
        for path in downloader.inputs:
            os.utime(path, (0, 0))
        assert downloader.is_complete(None)
        path = gaia_named.OUT_DIR / gaia_named.DR4_FILE
        pq.write_table(pq.read_table(path).drop_columns("dr3_source_id"), path)
        assert not downloader.is_complete(None)

    def test_a_cut_pair_answer_is_asked_again_in_halves(self, downloader, monkeypatch):
        """An id with one of its two pairs in a cut answer must not look single."""
        monkeypatch.setattr(gaia_tap, "DEFAULT_ROWS", 3)
        self.cut = True
        downloader.download()
        meta = json.loads(downloader.metadata_file.read_text())
        assert meta["certain_dr4_matches"] == 1
        assert self.asked[:3] == [[11, 12, 17], [11], [12, 17]]
