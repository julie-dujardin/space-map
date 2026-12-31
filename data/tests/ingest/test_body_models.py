"""Natural-body shape-model ingest: mesh parsing, GLB writing, DAMIT orientation."""

import json
import math
import os
import struct

import numpy as np
import pytest

from space_map_data.ingest.providers.models import bundle, config, metadata
from space_map_data.ingest.providers.models.bodies import glb_writer, mesh_formats
from space_map_data.ingest.providers.models.bodies.damit import (
    Citation,
    DamitModel,
    DamitProcessor,
    _parse_shape,
    _stamp_fresh,
    _write_stamp,
)
from space_map_data.ingest.providers.models.bodies.orientation import damit_to_iau

_OBLIQUITY_DEG = 23.4392911
_J2000_JD = 2451545.0


def _rotate(v: np.ndarray, axis: np.ndarray, deg: float) -> np.ndarray:
    """Rodrigues rotation of ``v`` about unit ``axis`` — the frontend's spin."""
    r = math.radians(deg)
    return (
        v * math.cos(r)
        + np.cross(axis, v) * math.sin(r)
        + axis * float(np.dot(axis, v)) * (1 - math.cos(r))
    )


def _frontend_prime_meridian(alpha: float, delta: float, w: float) -> np.ndarray:
    """Reconstruct the body +X axis exactly as bodyQuaternion would (equatorial)."""
    ra, dec = math.radians(alpha), math.radians(delta)
    pole = np.array(
        [math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)]
    )
    node = np.array([-math.sin(ra), math.cos(ra), 0.0])
    return _rotate(node, pole, w)


class TestMeshFormats:
    def test_vf_table(self, tmp_path):
        src = tmp_path / "s.tab"
        src.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        out = tmp_path / "o.obj"
        nv, nf = mesh_formats.table_to_obj(src, out)
        assert (nv, nf) == (3, 1)
        assert "f 1 2 3" in out.read_text()

    def test_counts_table_zero_based(self, tmp_path):
        # Header "nv nf", then verts, then 0-based faces → normalised to 1-based.
        src = tmp_path / "s.tab"
        src.write_text("3 1\n0 0 0\n1 0 0\n0 1 0\n0 1 2\n")
        out = tmp_path / "o.obj"
        nv, nf = mesh_formats.table_to_obj(src, out)
        assert (nv, nf) == (3, 1)
        assert "f 1 2 3" in out.read_text()

    def test_wrl_indexed_face_set(self, tmp_path):
        src = tmp_path / "s.wrl"
        src.write_text("point [ 0 0 0, 1 0 0, 0 1 0 ] coordIndex [ 0, 1, 2, -1 ]")
        out = tmp_path / "o.obj"
        nv, nf = mesh_formats.table_to_obj(src, out)
        assert (nv, nf) == (3, 1)

    def test_icq_cube(self, tmp_path):
        # q=1 → 6 faces × 4 verts, 2 tris per quad → 12 tris.
        src = tmp_path / "s.txt"
        verts = " ".join("0 0 0" for _ in range(6 * 4))
        src.write_text(f"1\n{verts}\n")
        out = tmp_path / "o.obj"
        mesh_formats.icq_to_obj(src, out)
        text = out.read_text()
        assert text.count("\nf ") + text.startswith("f ") >= 12

    @staticmethod
    def _cmod(indices: tuple[int, ...]) -> bytes:
        """One material, then one mesh with a normal ahead of each position."""
        rows = [(0, 0, 1, *p) for p in ((0, 0, 0), (1, 0, 0), (0, 1, 2))]
        return b"".join(
            [
                b"#celmodel_binary",
                struct.pack("<HHHfffH", 1001, 1003, 2, 1, 1, 1, 1002),
                struct.pack("<HHHHHHH", 1009, 1011, 3, 2, 0, 2, 1012),
                struct.pack("<HI", 1013, len(rows)),
                *(struct.pack("<6f", *row) for row in rows),
                struct.pack("<HII", 0, 0, len(indices)),
                struct.pack(f"<{len(indices)}I", *indices),
                struct.pack("<H", 1010),
            ]
        )

    def test_cmod_is_scaled_and_turned_z_up(self, tmp_path):
        src = tmp_path / "s.cmod"
        src.write_bytes(self._cmod((0, 1, 2)))
        out = mesh_formats.normalize_to_mesh(src, "cmod", tmp_path, scale=0.5)
        rows = [line.split() for line in out.read_text().splitlines()]
        verts = [[float(x) for x in r[1:]] for r in rows if r[0] == "v"]
        assert verts == [[0, 0, 0], [0.5, 0, 0], [0, -1, 0.5]]
        assert [r[1:] for r in rows if r[0] == "f"] == [["1", "2", "3"]]

    def test_cmod_index_out_of_range(self, tmp_path):
        src = tmp_path / "s.cmod"
        src.write_bytes(self._cmod((0, 1, 3)))
        with pytest.raises(ValueError, match="out of bounds"):
            mesh_formats.normalize_to_mesh(src, "cmod", tmp_path)

    def test_dsk_type2(self, tmp_path):
        """NAIF ships some shapes only as binary DSKs; round-trip one."""
        import spiceypy as spice

        verts = np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        plates = np.array([[1, 2, 3]])
        spaixd, spaixi = spice.dskmi2(
            verts, plates, 0.5, 4, 100_000, 100_000, 100_000, True, 10_000_000
        )
        src = tmp_path / "s.bds"
        handle = spice.dskopn(str(src), "test", 0)
        spice.dskw02(
            handle,
            center=499,
            surfid=1,
            dclass=2,
            fname="IAU_MARS",
            corsys=1,
            corpar=np.zeros(10),
            mncor1=-math.pi,
            mxcor1=math.pi,
            mncor2=-math.pi / 2,
            mxcor2=math.pi / 2,
            mncor3=0.0,
            mxcor3=2.0,
            first=-1e9,
            last=1e9,
            vrtces=verts,
            plates=plates,
            spaixd=spaixd,
            spaixi=spaixi,
        )
        spice.dskcls(handle, True)

        out = tmp_path / "o.obj"
        mesh_formats.dsk_to_obj(src, out)
        lines = out.read_text().splitlines()
        assert lines == ["v 0.0 0.0 1.0", "v 1.0 0.0 0.0", "v 0.0 1.0 0.0", "f 1 2 3"]

        scaled = tmp_path / "s.obj"
        mesh_formats.dsk_to_obj(src, scaled, scale=2.0)
        assert scaled.read_text().splitlines()[0] == "v 0.0 0.0 2.0"

    def test_grid_column_order(self, tmp_path):
        # Stooke archives put longitude first; lon_first must match the lat-first mesh.
        lats, lons = (-90.0, 0.0, 90.0), (0.0, 120.0, 240.0, 360.0)

        def rad(lat):  # varies with lat so a column swap is visible
            return 15.0 + lat / 90.0

        def vlines(path):
            lines = path.read_text().splitlines()
            return sorted(ln for ln in lines if ln.startswith("v "))

        latlon = "".join(f"{la} {lo} {rad(la)}\n" for la in lats for lo in lons)
        lonlat = "".join(f"{lo} {la} {rad(la)}\n" for la in lats for lo in lons)
        (tmp_path / "a.tab").write_text(latlon)
        (tmp_path / "b.tab").write_text(lonlat)
        mesh_formats.table_to_obj(tmp_path / "a.tab", tmp_path / "a.obj")
        mesh_formats.table_to_obj(
            tmp_path / "b.tab", tmp_path / "b.obj", lon_first=True
        )
        assert vlines(tmp_path / "a.obj") == vlines(tmp_path / "b.obj")


class TestGlbWriter:
    def test_tetrahedron_roundtrip(self, tmp_path):
        verts = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2]], dtype=np.float64)
        faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.int64)
        dst = tmp_path / "t.glb"
        glb_writer.write_glb(verts, faces, dst)
        bounds = metadata.gltf_bounds(dst)
        assert bounds is not None
        assert bounds["max_extent"] == 2.0
        assert bounds["min"] == [0.0, 0.0, 0.0]
        stats = metadata.gltf_stats(dst)
        assert stats["triangles"] == 4

    def test_payload_rides_in_the_asset(self, tmp_path):
        verts = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2]], dtype=np.float64)
        faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.int64)
        dst = tmp_path / "t.glb"
        glb_writer.write_glb(verts, faces, dst, bundle.asset_extras({"slug": "t"}))
        assert bundle.read_payload(dst) == {"slug": "t"}
        assert metadata.gltf_stats(dst)["triangles"] == 4


class TestDamitOrientation:
    def test_pole_ecliptic_north(self):
        # Ecliptic north pole → equatorial (RA 270°, Dec 90−ε).
        iau = damit_to_iau(0.0, 90.0, 5.0, 0.0, _J2000_JD)
        assert math.isclose(iau["pole_ra_0"], 270.0, abs_tol=1e-6)
        assert math.isclose(iau["pole_dec_0"], 90.0 - _OBLIQUITY_DEG, abs_tol=1e-6)

    def test_w_rate(self):
        iau = damit_to_iau(120.0, 30.0, 6.0, 45.0, _J2000_JD + 100.0)
        assert math.isclose(iau["w1"], 360.0 * 24.0 / 6.0, rel_tol=1e-12)

    def test_frontend_reconstructs_prime_meridian(self):
        # Derived (α,δ,w0,w1) through the frontend's body-X formula must reproduce
        # DAMIT's prime meridian, built here from the Kaasalainen matrices.
        for lam, beta, period, phi0, jd0 in [
            (35.0, -60.0, 7.3, 210.0, _J2000_JD + 1234.0),
            (200.0, 20.0, 12.0, 15.0, _J2000_JD - 800.0),
            (0.0, 0.0, 4.0, 0.0, _J2000_JD),
        ]:
            iau = damit_to_iau(lam, beta, period, phi0, jd0)
            w_at_jd0 = iau["w0"] + iau["w1"] * (jd0 - _J2000_JD)
            recon = _frontend_prime_meridian(
                iau["pole_ra_0"], iau["pole_dec_0"], w_at_jd0
            )
            truth = _damit_prime_meridian_equatorial(lam, beta, phi0)
            assert float(np.dot(recon, truth)) > 1 - 1e-9

    def test_pole_perpendicular_to_prime_meridian(self):
        iau = damit_to_iau(35.0, -60.0, 7.3, 210.0, _J2000_JD + 1234.0)
        ra, dec = math.radians(iau["pole_ra_0"]), math.radians(iau["pole_dec_0"])
        pole = np.array(
            [math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)]
        )
        w = iau["w0"]
        prime = _frontend_prime_meridian(iau["pole_ra_0"], iau["pole_dec_0"], w)
        assert abs(float(np.dot(pole, prime))) < 1e-9


class TestDamitPreferred:
    """One buildable model ships per asteroid no mission or radar model draws."""

    def _pick(
        self, tmp_path, monkeypatch, models, citations, claimed=frozenset(), built=None
    ) -> list[int]:
        monkeypatch.setattr(config, "DAMIT_DIR", tmp_path)
        for m in models:
            if built is None or m.model_id in built:
                m.dir.mkdir(parents=True, exist_ok=True)
                (m.dir / "shape.txt").write_text("")
        p = DamitProcessor(session=None, claimed_naif_ids=frozenset(claimed))
        p._models = models
        p._citations = citations
        p._asteroids = {m.asteroid_id: {"number": str(m.asteroid_id)} for m in models}
        return sorted(m.model_id for m in p._preferred())

    def _model(
        self, mid: int, aid: int = 1, *, dated: int = 0, nonconvex: bool = False
    ) -> DamitModel:
        return DamitModel(
            mid,
            aid,
            35.0,
            -60.0,
            7.3,
            2451800.5,
            0.0,
            None,
            nonconvex=nonconvex,
            dated=dated,
        )

    def test_the_newer_paper_beats_a_higher_id(self, tmp_path, monkeypatch):
        citations = {5: Citation("old", None, 2010), 3: Citation("new", None, 2021)}
        models = [self._model(5), self._model(3)]
        assert self._pick(tmp_path, monkeypatch, models, citations) == [3]

    def test_an_uncited_update_beats_an_older_paper(self, tmp_path, monkeypatch):
        models = [self._model(119), self._model(16321, dated=2026)]
        citations = {119: Citation("preliminary", None, 2002)}
        assert self._pick(tmp_path, monkeypatch, models, citations) == [16321]

    def test_a_resolved_shape_beats_a_newer_hull(self, tmp_path, monkeypatch):
        models = [self._model(272, nonconvex=True), self._model(271)]
        citations = {272: Citation("a", None, 2010), 271: Citation("b", None, 2015)}
        assert self._pick(tmp_path, monkeypatch, models, citations) == [272]

    def test_a_mirror_pair_takes_the_higher_id(self, tmp_path, monkeypatch):
        same = Citation("one paper", None, 2016)
        models = [self._model(7), self._model(8)]
        assert self._pick(tmp_path, monkeypatch, models, {7: same, 8: same}) == [8]

    def test_an_unbuildable_pick_falls_to_the_next(self, tmp_path, monkeypatch):
        models = [self._model(7), self._model(8)]
        picked = self._pick(tmp_path, monkeypatch, models, {}, built={7})
        assert picked == [7]

    def test_a_body_with_a_mission_model_gets_none(self, tmp_path, monkeypatch):
        models = [self._model(1, 433), self._model(2, 21)]
        claimed = {2_000_433}
        assert self._pick(tmp_path, monkeypatch, models, {}, claimed) == [2]

    def test_one_per_asteroid(self, tmp_path, monkeypatch):
        models = [self._model(1, 1), self._model(2, 2), self._model(3, 2)]
        assert self._pick(tmp_path, monkeypatch, models, {}) == [1, 3]

    def test_wanted_slugs_are_the_picks(self, tmp_path, monkeypatch):
        models = [self._model(1, 1), self._model(2, 1)]
        self._pick(tmp_path, monkeypatch, models, {})
        p = DamitProcessor(session=None)
        p._models = models
        p._citations = {}
        p._asteroids = {1: {"number": "1"}}
        monkeypatch.setattr(p, "available", lambda: True)
        monkeypatch.setattr(p, "_resolve_object_id", lambda aid, asteroids: "spkid-1")
        assert p.wanted_slugs() == {"damit-2"}


class TestDamitParsers:
    def test_parse_shape(self, tmp_path):
        src = tmp_path / "shape.txt"
        src.write_text("3 1\n0 0 0\n1 0 0\n0 1 0\n1 2 3\n")
        verts, faces = _parse_shape(src)
        assert verts.shape == (3, 3)
        assert faces.tolist() == [[0, 1, 2]]  # 1-based → 0-based

    def _model(self, tmp_path, monkeypatch, iauspin: str | None) -> DamitModel:
        from space_map_data.ingest.providers.models import config

        monkeypatch.setattr(config, "DAMIT_DIR", tmp_path)
        m = DamitModel(2, 1, 35.0, -60.0, 7.3, 2451800.5, 210.0, None, nonconvex=False)
        if iauspin is not None:
            m.dir.mkdir(parents=True)
            (m.dir / "IAUspin").write_text(iauspin)
        return m

    def test_iauspin_preferred_and_normalized_to_j2000(self, tmp_path, monkeypatch):
        # W₀ given at a non-J2000 epoch must be shifted back by rate·Δdays.
        m = self._model(tmp_path, monkeypatch, "68.0 73.0 1200.0\n2451546.0 100.0\n")
        row = DamitProcessor._iau_orientation(m)
        assert row["pole_ra_0"] == 68.0
        assert row["pole_dec_0"] == 73.0
        assert row["w1"] == 1200.0
        assert math.isclose(row["w0"], (100.0 - 1200.0) % 360.0)

    def test_iauspin_absent_falls_back_to_conversion(self, tmp_path, monkeypatch):
        m = self._model(tmp_path, monkeypatch, None)
        row = DamitProcessor._iau_orientation(m)
        assert row == damit_to_iau(35.0, -60.0, 7.3, 210.0, 2451800.5)


class TestDamitTechnique:
    """DAMIT's `nonconvex` flag separates convex lightcurve hulls from the
    solutions that needed resolved data, which the sidebar credits differently."""

    def _processor(self, tmp_path, monkeypatch) -> DamitProcessor:
        from space_map_data.ingest.providers.models import config

        tables = tmp_path / "tables"
        tables.mkdir(parents=True)
        (tables / "asteroids.csv").write_text("id,number,name\n1,1,Ceres\n")
        (tables / "asteroid_models.csv").write_text(
            "id,asteroid_id,lambda,beta,period,jd0,phi0,equiv_diameter,nonconvex\n"
            "5915,1,350,81,9.074173,2434407,0,938,1\n"
            "116,1,42,-30,5.1,2434407,0,,0\n"
        )
        monkeypatch.setattr(config, "DAMIT_DIR", tmp_path)
        return DamitProcessor(session=None)

    def test_nonconvex_models_are_credited_as_resolved(self, tmp_path, monkeypatch):
        models = {
            m.model_id: m for m in self._processor(tmp_path, monkeypatch)._load_models()
        }
        assert models[5915].nonconvex is True
        assert models[5915].technique == "lightcurve_resolved"
        assert models[116].nonconvex is False
        assert models[116].technique == "lightcurve_convex"

    def test_missing_flag_reads_as_convex(self, tmp_path, monkeypatch):
        from space_map_data.ingest.providers.models import config

        tables = tmp_path / "tables"
        tables.mkdir(parents=True)
        (tables / "asteroids.csv").write_text("id,number,name\n1,1,Ceres\n")
        (tables / "asteroid_models.csv").write_text(
            "id,asteroid_id,lambda,beta,period,jd0,phi0,equiv_diameter\n"
            "116,1,42,-30,5.1,2434407,0,\n"
        )
        monkeypatch.setattr(config, "DAMIT_DIR", tmp_path)
        (model,) = DamitProcessor(session=None)._load_models()
        assert model.technique == "lightcurve_convex"


class TestDamitStamp:
    """A model's GLB is rewritten when its shape, scale or payload changes."""

    def _stamp(self, tmp_path, diameter_km: float = 10.0):
        shape = tmp_path / "shape.txt"
        shape.write_text("3 1\n0 0 0\n1 0 0\n0 1 0\n1 2 3\n")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        (out_dir / "high.glb").write_bytes(b"glb")
        stamp = tmp_path / "stamp.json"
        _write_stamp(stamp, shape, diameter_km)
        return stamp, out_dir, shape

    def test_fresh_stamp(self, tmp_path):
        stamp, out_dir, shape = self._stamp(tmp_path)
        assert _stamp_fresh(stamp, out_dir, shape, 10.0)

    def test_metadata_version_bump_rewrites(self, tmp_path):
        stamp, out_dir, shape = self._stamp(tmp_path)
        data = json.loads(stamp.read_text())
        data["metadata"] = "v1-stale"
        stamp.write_text(json.dumps(data))
        assert not _stamp_fresh(stamp, out_dir, shape, 10.0)

    def test_changed_diameter_rewrites(self, tmp_path):
        stamp, out_dir, shape = self._stamp(tmp_path)
        assert not _stamp_fresh(stamp, out_dir, shape, 11.0)

    def test_missing_glb_is_stale(self, tmp_path):
        stamp, out_dir, shape = self._stamp(tmp_path)
        (out_dir / "high.glb").unlink()
        assert not _stamp_fresh(stamp, out_dir, shape, 10.0)

    def test_moved_shape_keeps_the_stamp(self, tmp_path):
        stamp, out_dir, shape = self._stamp(tmp_path)
        st = shape.stat()
        os.utime(shape, ns=(st.st_mtime_ns + 1, st.st_mtime_ns + 1))
        assert _stamp_fresh(stamp, out_dir, shape, 10.0)


def _damit_prime_meridian_equatorial(
    lam: float, beta: float, phi0: float
) -> np.ndarray:
    """Ground-truth body +X in equatorial coords from the Kaasalainen matrices."""

    def rz(g):
        c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
        return np.array([[c, s, 0], [-s, c, 0], [0, 0, 1.0]])

    def ry(g):
        c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
        return np.array([[c, 0, -s], [0, 1.0, 0], [s, 0, c]])

    def rx(g):
        c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
        return np.array([[1.0, 0, 0], [0, c, -s], [0, s, c]])

    a = rz(phi0) @ ry(90 - beta) @ rz(lam)
    prime_ecl = a.T @ np.array([1.0, 0, 0])
    prime_eq = rx(_OBLIQUITY_DEG) @ prime_ecl
    return prime_eq / np.linalg.norm(prime_eq)


class TestDamitAuthorship:
    """DAMIT distributes the mesh; the inversion is someone else's work, so the
    bundle credits the paper's authors when the archive names them."""

    def _processor(self, tmp_path, monkeypatch, refs: str, joins: str):
        from space_map_data.ingest.providers.models import config

        tables = tmp_path / "tables"
        tables.mkdir(parents=True)
        (tables / "asteroids.csv").write_text("id,number,name\n1,1,Ceres\n")
        (tables / "asteroid_models.csv").write_text(
            "id,asteroid_id,lambda,beta,period,jd0,phi0,equiv_diameter,nonconvex\n"
            "5915,1,350,81,9.074173,2434407,0,938,1\n"
        )
        (tables / "references.csv").write_text(refs)
        (tables / "asteroid_models_references.csv").write_text(joins)
        monkeypatch.setattr(config, "DAMIT_DIR", tmp_path)
        return DamitProcessor(session=None)

    _REFS = (
        "id,author_short,year,title,journal\n"
        "660,Vernazza et al.,2021,VLT/SPHERE imaging survey,A&A\n"
        "100,Ďurech et al.,2011,Earlier solution,Icarus\n"
    )

    def test_byline_credits_the_authors(self, tmp_path, monkeypatch):
        p = self._processor(
            tmp_path,
            monkeypatch,
            self._REFS,
            "id,asteroid_model_id,reference_id\n1,5915,660\n",
        )
        citation = p._load_citations()[5915]
        assert citation.author == "Vernazza et al. (2021)"
        assert "VLT/SPHERE imaging survey" in citation.text

    def test_newest_paper_wins_the_byline(self, tmp_path, monkeypatch):
        p = self._processor(
            tmp_path,
            monkeypatch,
            self._REFS,
            "id,asteroid_model_id,reference_id\n1,5915,100\n2,5915,660\n",
        )
        citation = p._load_citations()[5915]
        assert citation.author == "Vernazza et al. (2021)"
        # The full line still lists both, in join order.
        assert citation.text.count(";") == 1

    def test_no_short_author_falls_back_to_the_catalog(self, tmp_path, monkeypatch):
        p = self._processor(
            tmp_path,
            monkeypatch,
            "id,author,year,title,journal\n660,A Long Author List,2021,Some paper,A&A\n",
            "id,asteroid_model_id,reference_id\n1,5915,660\n",
        )
        assert p._load_citations()[5915].author is None
