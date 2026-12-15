"""The central black holes of galaxies: their sources, their hosts and their
masses at the host's distance."""

import math

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies import black_holes as constants
from space_map_data.download.providers.catalogues.wikidata_simbad import (
    HoleItem,
    SimbadItem,
)
from space_map_data.export.extrasolar import citations
from space_map_data.extrasolar import families
from space_map_data.extrasolar.engine import IngestRun
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies import ingest as galaxy_ingest
from space_map_data.extrasolar.galaxies.holes import mass_factor
from space_map_data.extrasolar.galaxies.idents import Idents, spelling
from space_map_data.extrasolar.galaxies.sources import black_holes
from space_map_data.extrasolar.galaxies.sources.black_holes import (
    BlackHoles,
    Entry,
    hole_items,
)
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Placed
from space_map_data.extrasolar.galaxies.sources.hecate import Hecate
from space_map_data.extrasolar.galaxies.sources.places import Places, Positions
from space_map_data.extrasolar.sources import galaxies as galaxies_list
from space_map_data.extrasolar.tables import (
    AGN_BLACK_HOLE_MASSES,
    BLACK_HOLE_LITERATURE,
    BLACK_HOLE_MASS,
    METADATA,
    REDSHIFT,
    VAN_DEN_BOSCH_2016,
)
from tests.extrasolar.conftest import id_of, table_rows
from tests.extrasolar.test_galaxy_groups import NO_FLOW, hecate_line, write_gz


def vdb_line(name, distance, log_mass, upper, lower, method, refs, flag=" "):
    line = [" "] * 119
    for start, text in (
        (1, f"{name:<14}"),
        (16, flag),
        (18, f"{distance:8.3f}"),
        (32, f"{log_mass:5.2f}"),
        (38, f"{upper:4.2f}"),
        (43, f"{lower:4.2f}"),
        (105, f"{method:<6}"),
        (112, f"{refs:<8}"),
    ):
        line[start - 1 : start - 1 + len(text)] = text
    return "".join(line)


class TestVanDenBosch:
    """Tables 2 and 3: upper limits are no masses, and of a galaxy's two rows
    the better method stays."""

    def test_rows(self, tmp_path):
        (tmp_path / "refs.dat").write_text(
            "  7 2013ApJ...770...86W Walsh et al.\n"
            " 24 2012ApJ...755...60D Denney et al.\n"
            " 46 2005ApJ...618..618K Kondratko et al.\n"
            " 56 2011ApJ...728..100M McConnell et al.\n"
            " 95 2004PASJ...56..605Y Yamauchi et al.\n"
        )
        (tmp_path / "table2.dat").write_text(
            "\n".join(
                [
                    vdb_line("NGC4486", 16.7, 9.58, 0.12, 0.12, "gas", "7"),
                    vdb_line("NGC3227", 23.8, 7.32, 0.23, 0.23, "star", "56a"),
                    # An upper limit: the lower error reaches no mass.
                    vdb_line("NGC4435", 16.7, 6.88, 0.0, 6.88, "gas", "7"),
                    vdb_line("NGC1068", 15.9, 6.92, 0.05, 0.05, "maser", "95;46"),
                ]
            )
            + "\n"
        )
        (tmp_path / "table3.dat").write_text(
            vdb_line("MW", 0.008, 6.63, 0.05, 0.05, "star", "56", "2")
            + "\n"
            + vdb_line("NGC3227", 23.8, 6.75, 0.21, 0.21, "reverb", "24", "3")
            + "\n"
        )
        found = {e.id: e for e in black_holes.read_van_den_bosch(tmp_path)}
        assert set(found) == {"NGC4486", "NGC3227", "NGC1068", "MW"}
        assert found["NGC3227"].method == constants.STELLAR_DYNAMICS
        assert found["NGC3227"].references == ("2011ApJ...728..100M",)
        assert found["NGC1068"].references == (
            "2004PASJ...56..605Y",
            "2005ApJ...618..618K",
        )
        m87 = found["NGC4486"]
        assert m87.method == constants.GAS_DYNAMICS
        assert math.isclose(m87.mass, 10**9.58)
        assert math.isclose(m87.lower, 10**9.46)
        assert math.isclose(m87.distance, 16.7e6)
        assert found["MW"].host == "milky-way"


def measurement(line, lag, dispersion, *works):
    """A row of the table of measurements of an AGN's page."""
    links = "".join(
        f"<pref><a href='http://scixplorer.org/abs/{bibcode}'><i> {bibcode} </a></pref>"
        for bibcode in works
    )
    cells = [line, "1 - 2", "...", "", lag, "...", dispersion, "...", links]
    return (
        "<tr>"
        + "".join(f"<td><center> {cell} </td>" for cell in cells)
        + "<td>43.6</td><td></td></tr>"
    )


class TestAgnDatabase:
    """The masses of the CSV with the other names of the HTML table and the
    works of each AGN's page: those of the measurements with a centroid lag
    and a line dispersion, each once. An object with no mass is left out, a
    quoted name loses its quotes, and an AGN with no page has no works."""

    def test_rows(self, tmp_path):
        (tmp_path / "mbh.csv").write_text(
            "File created: 2026-12-10\n"
            "<f> value applied = 4.3\n"
            'Object,"Right Ascension",Declination,Redshift,"log M_BH",'
            '"+err(log M_BH)","-err(log M_BH)"\n'
            "NGC5548,14:17:59.5,+25:08:12,0.01718,7.69,0.016,0.016\n"
            "Mrk142,10:25:31.3,+51:40:35,0.04494,NAN,NAN,NAN\n"
            '"SDSS J074352+271240",07:43:52.0,+27:12:40,0.2520,7.93,0.1,0.1\n'
            "Mrk817,14:36:22.1,+58:47:39,0.03145,7.59,0.07,0.07\n"
            "NGC4151,12:10:32.6,+39:24:21,0.00332,7.56,0.05,0.05\n"
        )
        (tmp_path / "agnmass.html").write_text(
            "<table><tr><td><a href='details.php?varname=33'><img src='Play.png'>"
            "</a></td><td><a href='details.php?varname=33'> NGC5548 </a> </td>"
            "<td>&ensp; 7.692 &ensp;</td><td> Mrk1509 &emsp; Mrk9027 &emsp; </td>"
            "</tr><tr><td><a href='details.php?varname=80'> SDSS J074352+271240"
            " </a> </td><td></td></tr><tr><td><a href='details.php?varname=81'>"
            " Mrk817 </a> </td><td></td></tr></table>"
        )
        (tmp_path / "details-33.html").write_text(
            "<table><tr><th>Reverberation Measurements</th></tr>"
            + measurement("H&beta;", "14.3", "1293", "2012ApJ...755...60G")
            # No line dispersion: the row gives no mass.
            + measurement("H&beta;", "8.7", "...", "2014ApJ...782...45D")
            + measurement(
                "He II", "2.7", "3001", "2012ApJ...755...60G", "2016A%26A...587A..43S"
            )
            + "</table>"
        )
        (tmp_path / "details-80.html").write_text("<table></table>")
        entry, sdss, no_file, no_page = black_holes.read_agn(tmp_path)
        assert entry.names == ["NGC5548", "Mrk1509", "Mrk9027"]
        assert entry.references == ("2012ApJ...755...60G", "2016A&A...587A..43S")
        assert sdss.references == ()
        assert no_file.references == no_page.references == ()
        assert no_page.names == ["NGC4151"]
        assert sdss.names == ["SDSS J074352+271240"]
        assert entry.method == constants.REVERBERATION
        assert math.isclose(entry.ra, 214.497917, abs_tol=1e-5)
        assert math.isclose(entry.dec, 25.136667, abs_tol=1e-5)
        assert math.isnan(entry.distance)


class TestMassFactor:
    """A mass from an angle scales with the host's angular-diameter distance
    over the paper's distance. A reverberation or orbit mass, a mass whose
    work fits the distance, and a mass with no paper distance do not."""

    def test_factor(self):
        methods = [
            constants.GAS_DYNAMICS,
            constants.REVERBERATION,
            constants.MASER,
            constants.SHADOW,
            constants.ORBITS,
            constants.MASER,
        ]
        found = mass_factor(
            pa.array(methods),
            np.array([False, False, False, False, False, True]),
            np.array([8e6, 8e6, np.nan, 8e6, 8e6, 8e6]),
            np.array([16.0, 16.0, 16.0, np.nan, 16.0, 16.0]),
        )
        z = cosmology.redshift_of_comoving(16.0)
        assert math.isclose(found[0], 16e6 / (1 + z) / 8e6)
        assert 1.99 < found[0] < 2.0
        assert list(found[1:]) == [1.0] * 5

    def test_the_papers_that_fit_the_distance(self):
        fitted = {
            key for key, hole in constants.LITERATURE.items() if hole.fits_distance
        }
        assert fitted == {"sgr-a-star", "ngc-4258"}


# SIMBAD objects: oid, main id, ra, dec, names, PGC numbers.
OBJECTS = [
    (31, "M 106", 184.739583, 47.303972, ["M 106", "NGC 4258"], [39600]),
    (32, "M 87", 187.705930, 12.391123, ["M 87", "NGC 4486"], [41361]),
    (33, "NGC 5548", 214.498042, 25.136794, ["NGC 5548", "Mrk 1509"], [51074]),
    # A galaxy that SIMBAD knows with no position.
    (34, "NGC 7777", math.nan, math.nan, ["NGC 7777"], [70777]),
]
# The NED names of HECATE rows, by PGC number.
NED = {41361: "NGC 4486", 51074: "NGC 5548"}
# Two galaxies 3″ apart, each with a nucleus, and a survey galaxy that no pass
# keeps: ra, dec, velocity.
PAIR = ((250.0, 2.0, 7000.0), (250.0, 2.0 + 3 / 3600, 7300.0))
SURVEY = (120.0, 30.0, 0.05)


def idents() -> Idents:
    names = [name for *_, given, _ in OBJECTS for name in given]
    oids = [oid for oid, *_, given, _ in OBJECTS for _ in given]
    pgc = [(oid, number) for oid, *_, numbers in OBJECTS for number in numbers]
    basic = pa.table(
        {
            "oid": pa.array([o[0] for o in OBJECTS], pa.int64()),
            "main_id": [o[1] for o in OBJECTS],
            "otype": ["G"] * len(OBJECTS),
            "ra": [o[2] for o in OBJECTS],
            "dec": [o[3] for o in OBJECTS],
        }
    )
    return Idents.of(
        spelling(pa.array(names)),
        np.array(oids),
        np.array([p[0] for p in pgc]),
        np.array([p[1] for p in pgc]),
        basic,
        np.zeros(0, np.int64),
    )


def entry(
    id_, names, method, mass, distance=math.nan, ra=math.nan, dec=math.nan, z=math.nan
):
    return Entry(
        id_,
        names,
        ra,
        dec,
        z,
        mass,
        mass * 0.9,
        mass * 1.1,
        method,
        distance,
        (),
        "milky-way" if id_ == "MW" else None,
    )


def survey() -> Placed:
    """A survey index with one row, which no pass holds."""
    ra, dec, z = SURVEY
    return Placed(
        ("survey", "dr1"),
        np.array([ra]),
        np.array([dec]),
        lambda at: (np.array(["7"] * len(at)), np.full(len(at), z)),
    )


def hole_item(qid, host, articles=1):
    return HoleItem(qid, host, None, None, articles)


class TestHoleItems:
    """An item of a hole takes the hole of the galaxy item that it is tied
    to, when it reaches one hole only and no item with more articles takes
    it. A galaxy's own item is never a hole's."""

    def test_items(self):
        found, two = hole_items(
            [
                hole_item("Q237284", "Q321", 12),
                hole_item("Q237284", "Q649112", 12),
                hole_item("Q3841190", "Q14041", 4),
                # Fewer articles than M87*.
                hole_item("Q900", "Q14041", 2),
                # Tied to two galaxies with holes.
                hole_item("Q901", "Q321"),
                hole_item("Q901", "Q14041"),
                # Tied to a galaxy with no hole.
                hole_item("Q902", "Q2469"),
                # The item of a galaxy.
                hole_item("Q14041", "Q321"),
            ],
            {"Q321": 1, "Q14041": 2},
            {"Q321", "Q14041", "Q2469"},
        )
        assert {key: item.qid for key, item in found.items()} == {
            1: "Q237284",
            2: "Q3841190",
        }
        assert two == ["Q901"]

    def test_a_tie_goes_to_the_lowest_qid(self):
        found, _ = hole_items(
            [hole_item("Q20", "Q1"), hole_item("Q3", "Q1")], {"Q1": 7}, ()
        )
        assert found[7].qid == "Q3"


class TestIngest:
    """One hole per host galaxy, whatever the sources that list it and the
    claims that reach it: the paper table wins with a better method or a tie,
    a hole sits at its host's point and distance, and its key is its host's.
    An entry that claims no galaxy row, whose claim reaches no galaxy, or
    whose host has no position, gives no hole. A hole takes the item of a
    hole that is tied to its galaxy's item: the galaxy list's, or the item
    of the galaxy's SIMBAD object. An item of a hole that the Wikidata pass
    puts on an object keeps that object."""

    def test_holes(self, root, backup, tmp_path):
        hecate_dir = tmp_path / "hecate"
        hecate_dir.mkdir()
        rows = [(o[5][0], o[2], o[3]) for o in OBJECTS[:3]]
        velocities = [448.0, 1284.0, 5149.0]
        galaxies_in = [(*row, v) for row, v in zip(rows, velocities, strict=True)]
        galaxies_in += [(80001, *PAIR[0]), (80002, *PAIR[1])]
        write_gz(
            hecate_dir / "hecate.dat.gz",
            # NED's names link the rows of M 87 and NGC 5548 to their SIMBAD
            # objects.
            [hecate_line(*galaxy, ned=NED.get(galaxy[0], "")) for galaxy in galaxies_in]
            + [hecate_line(70777, 300.0, -40.0, 900.0)],
        )
        numbers = [g[0] for g in galaxies_in] + [70777]
        places = Positions(
            "HECATE",
            np.array(numbers),
            np.array([g[1] for g in galaxies_in] + [300.0]),
            np.array([g[2] for g in galaxies_in] + [-40.0]),
        )
        placed = Centres(Places((lambda: places,)), (survey,))
        c = 299_792.458
        holes = BlackHoles(
            placed,
            {
                BLACK_HOLE_LITERATURE: black_holes.read_literature,
                AGN_BLACK_HOLE_MASSES: lambda: [
                    # A name that SIMBAD does not know: its position reaches
                    # the HECATE row of NGC 5548.
                    entry(
                        "NGC5548",
                        ["NGC5548-agn"],
                        constants.REVERBERATION,
                        4.9e7,
                        ra=214.497917,
                        dec=25.136667,
                        z=5149.0 / c,
                    ),
                    # A second entry of the database for NGC 5548.
                    entry(
                        "Mrk1509",
                        ["Mrk1509-agn"],
                        constants.REVERBERATION,
                        5.1e7,
                        ra=214.497917,
                        dec=25.136667,
                        z=5149.0 / c,
                    ),
                    entry(
                        "PAIR-N",
                        ["PAIR-N"],
                        constants.REVERBERATION,
                        2e7,
                        ra=PAIR[0][0],
                        dec=PAIR[0][1],
                        z=PAIR[0][2] / c,
                    ),
                    # The survey row is no object of the run.
                    entry(
                        "J0800+3000",
                        ["J0800+3000"],
                        constants.REVERBERATION,
                        1e8,
                        ra=SURVEY[0],
                        dec=SURVEY[1],
                        z=SURVEY[2],
                    ),
                ],
                VAN_DEN_BOSCH_2016: lambda: [
                    entry("NGC4258", ["NGC4258"], constants.MASER, 3.8e7, 7.3e6),
                    entry(
                        "NGC4486", ["NGC4486"], constants.GAS_DYNAMICS, 3.8e9, 16.7e6
                    ),
                    entry("MW", ["MW"], constants.STELLAR_DYNAMICS, 4.3e6, 8e3),
                    # Its PGC number reaches NGC 5548 by name.
                    entry("NGC5548", ["NGC5548"], constants.REVERBERATION, 5.0e7),
                    # The other nucleus, 3″ away, of the other galaxy.
                    entry(
                        "PAIR-S",
                        ["PAIR-S"],
                        constants.GAS_DYNAMICS,
                        3e7,
                        3e7,
                        ra=PAIR[1][0],
                        dec=PAIR[1][1],
                        z=PAIR[1][2] / c,
                    ),
                    entry("NGC7777", ["NGC7777"], constants.GAS_DYNAMICS, 1e8, 3e7),
                    entry("NGC9999", ["NGC9999"], constants.GAS_DYNAMICS, 1e8, 3e7),
                ],
            },
            lambda: [
                hole_item("Q237284", "Q321", 12),
                hole_item("Q3841190", "Q14041", 4),
                hole_item("Q900", "Q14041", 2),
                hole_item("Q901", "Q321"),
                hole_item("Q901", "Q14041"),
                # NGC 4258's item, which no galaxy row carries.
                hole_item("Q902", "Q14042"),
                # More articles than M87*, but the item of NGC 5548's SIMBAD
                # object.
                hole_item("Q903", "Q14041", 9),
            ],
        )
        catalogues = (Hecate(hecate_dir), holes, *holes.masses())
        prepared = galaxy_ingest.prepare(
            catalogues,
            [
                SimbadItem("Q14041", "M 87", "Messier 87", None, 30),
                SimbadItem("Q903", "NGC 5548", None, None, 9),
            ],
            lambda families, names: idents(),
            galaxies={},
        )
        assert holes.unmatched == [(VAN_DEN_BOSCH_2016, "NGC9999")]
        with IngestRun.start(root, backup) as run:
            run.add(galaxies_list.GALAXY_LIST, [galaxies_list.engine_rows()])
            tree = galaxy_ingest.add_passes(run, True, prepared)
            tree.flow = lambda: NO_FLOW
            run.commit()
        assert holes.unreached == [(AGN_BLACK_HOLE_MASSES, "J0800+3000")]
        assert holes.shared == [(AGN_BLACK_HOLE_MASSES, "Mrk1509")]
        meta = {r["id"]: r for r in table_rows(root, METADATA.slug).to_pylist()}
        galaxies = {r["id"]: r for r in table_rows(root, REDSHIFT.slug).to_pylist()}
        found = {
            meta[r["id"]]["parent"]: r
            for r in table_rows(root, BLACK_HOLE_MASS.slug).to_pylist()
        }
        assert len(found) == 6 == table_rows(root, BLACK_HOLE_MASS.slug).num_rows
        hecate = catalogues[0].source
        milky_way = id_of(root, galaxies_list.GALAXY_LIST, "milky-way")
        ngc4258, m87, ngc5548, north, south = (
            id_of(root, hecate, p) for p in (39600, 41361, 51074, 80001, 80002)
        )
        assert set(found) == {milky_way, ngc4258, m87, ngc5548, north, south}
        # A hole's key is its host's cross id of the highest rank.
        assert found[ngc5548]["id"] == id_of(root, holes.source, "pgc:leda:51074")
        assert found[milky_way]["id"] == id_of(
            root, holes.source, "galaxy:key:milky-way"
        )

        sgr_a = found[milky_way]
        assert meta[sgr_a["id"]]["name"] == "Sgr A*"
        assert meta[sgr_a["id"]]["class"] == "black hole"
        assert sgr_a["class_basis"] == "confirmed"
        assert (sgr_a["mass_method"], sgr_a["mass_source"]) == (
            constants.ORBITS,
            BLACK_HOLE_LITERATURE,
        )
        assert sgr_a["mass_reference"] == [
            {"source": BLACK_HOLE_LITERATURE, "reference": "gravity_2022"}
        ]
        assert sgr_a["ra"] == galaxies[milky_way]["ra"]

        for host, paper in ((m87, "m87-star"), (ngc4258, "ngc-4258")):
            hole, galaxy = found[host], galaxies[host]
            given = constants.LITERATURE[paper]
            assert (hole["mass_method"], hole["paper_distance"]) == (
                given.method,
                given.distance,
            )
            assert hole["paper_distance_fitted"] is given.fits_distance
            assert (hole["ra"], hole["dec"]) == (galaxy["ra"], galaxy["dec"])
            assert hole["adopted_distance"] == galaxy["adopted_distance"]
            assert hole["adopted_method"] == "host"
        # M87*'s mass scales to its host's distance. NGC 4258's work fits the
        # distance, so its mass holds at that distance only.
        comoving = galaxies[m87]["adopted_distance"] / 1e6
        diameter = comoving * 1e6 / (1 + cosmology.redshift_of_comoving(comoving))
        given = constants.LITERATURE["m87-star"]
        assert math.isclose(
            found[m87]["mass"], given.mass * diameter / given.distance, rel_tol=1e-6
        )
        assert math.isclose(found[ngc4258]["mass"], 4.0e7, rel_tol=1e-6)
        assert meta[found[m87]["id"]]["name"] == "M87*"
        assert meta[found[ngc4258]["id"]]["name"] is None
        assert {
            row["catalogue_id"]: row["claims"][0]["catalogue_id"]
            for row in holes.items.to_pylist()
        } == {
            "Q237284": "galaxy:key:milky-way",
            "Q3841190": "pgc:leda:41361",
        }
        assert {
            row["catalogue_id"]: row["claims"][0]["catalogue_id"]
            for row in galaxy_ingest.items(prepared).to_pylist()
            if row["catalogue_id"] == "Q903"
        } == {"Q903": "33"}

        # The database reaches NGC 5548 by position, van den Bosch by name:
        # one hole. The database comes first, and reverberation does not
        # scale.
        reverberation = found[ngc5548]
        assert reverberation["mass_source"] == AGN_BLACK_HOLE_MASSES
        assert math.isclose(reverberation["mass"], 4.9e7, rel_tol=1e-6)
        assert found[ngc5548]["id"] in galaxies[ngc5548]["members"]

        # Each nucleus of the pair is the hole of its own galaxy.
        assert found[north]["mass_source"] == AGN_BLACK_HOLE_MASSES
        assert found[south]["mass_source"] == VAN_DEN_BOSCH_2016
        assert math.isclose(found[south]["paper_mass"], 3e7, rel_tol=1e-6)


def test_every_hole_is_supermassive():
    rows = pa.table({"class_basis": ["confirmed", "confirmed"]})
    published, estimated = families.of_rows(BLACK_HOLE_MASS.slug, rows)
    bit = families.BIT["supermassive-black-hole"]
    assert families.has(published, bit).all()
    assert not estimated.any()


def test_citations():
    found = citations.work(BLACK_HOLE_LITERATURE, "eht_2019")
    assert found is not None and found["url"] == (
        "https://doi.org/10.3847/2041-8213/ab1141"
    )
    assert citations.work(BLACK_HOLE_LITERATURE, "no_such_paper") is None
    for source in (VAN_DEN_BOSCH_2016, AGN_BLACK_HOLE_MASSES):
        found = citations.work(source, "2013ApJ...770...86W")
        assert found is not None
        assert found["url"] == "https://ui.adsabs.harvard.edu/abs/2013ApJ...770...86W"
