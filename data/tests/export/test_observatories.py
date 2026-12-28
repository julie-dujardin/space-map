"""Tests for the files of the observatories, ground stations and telescopes."""

import csv
import gzip

import orjson
import pytest
from sqlalchemy.orm import Session

from space_map_data.constants.nomenclature.observatories import (
    SITE_TYPES,
    ground_places,
)
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.names import ObjectNames
from space_map_data.export.nomenclature import observatories
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import ObjectType, OrbitClass
from space_map_data.models.object.johnston import JohnstonMoon, JohnstonSystem
from space_map_data.models.object.mpc_discovery import MPCDiscovery
from space_map_data.models.object.sbdb import SBDB
from space_map_data.tracking.dailylog import DailyLog
from tests.conftest import EntityStub, labelled, make_object
from tests.extrasolar.export_registry import planet, star, write_registry

pytestmark = pytest.mark.usefixtures("overlay")

VOYAGER_2 = "probe-49000448"


def _add_places(session: Session) -> None:
    session.add(make_object())
    session.flush()
    for place in ground_places():
        session.add(
            Feature(
                feature_id=place.slug,
                source=FeatureSource.telescopes,
                object_id="naif-399",
                parent_feature_id=place.parent,
                name=place.name,
                target="EARTH",
                center_lat=place.lat,
                center_lon=place.lon,
                feature_type_code=SITE_TYPES[place.type],
                wikidata_qid=place.qid,
            )
        )


def _small_body(session: Session, number: int, kind=ObjectType.asteroid) -> str:
    object_id = f"spkid-{number}"
    session.add(make_object(id=object_id, name=f"Body {number}", object_type=kind))
    session.flush()
    return object_id


def _asteroid(
    session: Session, number: int, site: str | None, date: str, by: str
) -> None:
    object_id = _small_body(session, number)
    session.add(MPCDiscovery(object_id=object_id, date=date, site=site, discoverers=by))


def _comet(session: Session, number: int, full_name: str) -> None:
    object_id = _small_body(session, number, ObjectType.comet)
    session.add(
        SBDB(
            spkid=str(number),
            object_id=object_id,
            full_name=full_name,
            class_=OrbitClass.HTC,
        )
    )


def _moon(session: Session, number: int, facility: str) -> None:
    parent = _small_body(session, number)
    moon = _small_body(session, 120000000 + number)
    session.add(JohnstonSystem(object_id=parent, page="am", designation=f"({number})"))
    session.flush()
    session.add(
        JohnstonMoon(
            object_id=moon,
            parent_object_id=parent,
            label="secondary",
            discovery_date="2005-10",
            discovery_facility=facility,
        )
    )


@pytest.fixture
def signals(tmp_path, monkeypatch):
    monkeypatch.setattr(observatories, "BOT_DIR", tmp_path / "bot")
    log = tmp_path / "bot" / "events"
    log.mkdir(parents=True)
    rows = [
        ("2026-08-31T10:00:00+00:00", "VGR2", "DSS43"),
        ("2026-09-01T10:00:00+00:00", "VGR2", "DSS43"),
        ("2026-09-01T12:00:00+00:00", "VGR2", "DSS43"),
        ("2026-09-02T10:00:00+00:00", "B101", "DSS43"),
        ("2026-09-03T10:00:00+00:00", "GBRA", "DSS43"),
        ("2026-09-04T10:00:00+00:00", "VGR2", "DSS99"),
    ]
    lines = [orjson.dumps({"t": t, "c": c, "d": d}) for t, c, d in rows]
    unreadable = orjson.dumps({"t": "2026-09-05T10:00:00+00:00", "text": "?"})
    (log / "2026-08-31.jsonl").write_bytes(
        b"".join(line + b"\n" for line in [*lines, unreadable])
    )
    assert len(list(DailyLog(log).records())) == 7


@pytest.fixture
def planets(tmp_path, monkeypatch):
    """Three planets: found by the ESO 3.6 m, by a survey of many places, and
    from space."""
    built = write_registry(
        tmp_path / "reg",
        [star(10.0, 5.0, 50.0, name="Near")],
        planets=[
            planet(0, n, letter=letter) for n, letter in ((1, "b"), (2, "c"), (3, "d"))
        ],
    )
    export_extrasolar(
        built.root, tmp_path / "tiles", workers=1, cultures_dir=tmp_path / "none"
    )
    archive = tmp_path / "pscomppars.csv"
    with archive.open("w", newline="") as fh:
        rows = csv.writer(fh)
        rows.writerow(["objectid", "disc_locale", "disc_facility", "disc_telescope"])
        rows.writerow(["3.01", "Ground", "La Silla Observatory", "3.6 m ESO Telescope"])
        rows.writerow(["3.02", "Ground", "SuperWASP", "Canon 200mm f/1.8L"])
        rows.writerow(["3.03", "Space", "Kepler", "0.95 m Kepler Telescope"])
    monkeypatch.setattr(observatories, "PSCOMPPARS", archive)
    return f"x-{built.ids[0]}-b-1", tmp_path / "tiles"


@pytest.fixture
def found(session, planets, signals, overlay):
    overlay.write_text(
        "- {slug: hidden, name: Hidden, lat: 1, lon: 2, country: FR, kind: radio,"
        " label: false}"
    )
    _add_places(session)
    _asteroid(session, 1, "Palomar", "2002-03-04", "NEAT")
    _asteroid(session, 2, "Palomar", "1960-09-24", "K. Sarneczky, T. Gehrels")
    _asteroid(session, 3, "Palomar", "1960-09-25", "K. Sárneczky")
    _asteroid(session, 4, "Nowhere", "1960-09-25", "T. Gehrels")
    _asteroid(session, 5, None, "1801-01-01", "G. Piazzi")
    _comet(session, 11, "C/2001 A2-A (LINEAR)")
    _comet(session, 12, "C/2001 A2-B (LINEAR)")
    _comet(session, 13, "C/2022 E3 (ZTF)")
    _comet(session, 14, "C/2023 A3 (Tsuchinshan-ATLAS)")
    _moon(session, 21, "Arecibo Observatory, Puerto Rico; Ondrejov Observatory")
    _moon(session, 22, "Very Large Telescope, ESO, Cerro Paranal, Chile")
    session.add(
        make_object(id=VOYAGER_2, name="Voyager 2", object_type=ObjectType.spacecraft)
    )
    session.commit()
    qid = next(p.qid for p in ground_places() if p.slug == "palomar") or ""
    names = ObjectNames(EntityStub({qid: labelled({"fr": "Mont Palomar"})}), session)
    return observatories.build_observatories(session, names, planets[1])


class TestPlaces:
    def test_every_place_with_a_label_has_its_facts(self, found):
        assert ground_places()[-1].slug == "hidden"
        assert found.places.keys() == {p.slug for p in ground_places()[:-1]}
        site = found.places["kitt-peak"]
        assert (site["type"], site["country"], site["opened"]) == (
            "observatory",
            "US",
            1958,
        )
        telescope = found.places["hale-telescope"]
        assert telescope["parent"] == "palomar"
        assert telescope["light"]
        assert "under_construction" not in telescope


class TestDiscoveries:
    """A site has the discoveries of its telescopes too."""

    def test_asteroids(self, found):
        assert found.places["palomar"]["asteroids"] == {
            "n": 3,
            "by_year": {1960: 2, 2002: 1},
            "found_by": [
                {"name": "K. Sárneczky", "n": 2},
                {"name": "NEAT", "n": 1},
                {"name": "T. Gehrels", "n": 1},
            ],
        }
        telescope = found.places["samuel-oschin-telescope"]["asteroids"]
        assert telescope["by_year"] == {2002: 1}

    def test_the_fragments_of_a_comet_count_once(self, found):
        site = found.places["lincoln-laboratory-test-site"]
        assert site["comets"] == {"n": 1, "names": ["LINEAR"]}
        assert found.places["palomar"]["comets"] == {"n": 1, "names": ["ZTF"]}

    def test_exoplanets(self, found, planets):
        listed = [{"id": planets[0], "year": 2000}]
        assert found.places["eso-3-6m"]["exoplanets"] == listed
        assert found.places["la-silla"]["exoplanets"] == listed
        assert sum("exoplanets" in place for place in found.places.values()) == 2

    def test_a_moon_found_by_several_places_is_shared(self, found):
        moon = {
            "id": "spkid-120000021",
            "parent": "spkid-21",
            "date": "2005-10",
            "shared": True,
        }
        for slug in ("arecibo", "arecibo-telescope", "ondrejov"):
            assert found.places[slug]["moons"] == [moon]

    def test_a_telescope_and_its_site_are_one_place(self, found):
        moon = {"id": "spkid-120000022", "parent": "spkid-22", "date": "2005-10"}
        for slug in ("paranal", "very-large-telescope"):
            assert found.places[slug]["moons"] == [moon]


class TestSignals:
    def test_the_signals_of_a_dish(self, found):
        dish = found.places["dss-43"]["signals"]
        assert dish == {
            "by_month": {"2026-08": 1, "2026-09": 3},
            "last": "2026-09-02",
            "spacecraft": [{"id": VOYAGER_2, "days": 2}],
        }
        assert found.signals == {"since": "2026-08-31", "until": "2026-09-02"}


def test_the_files_have_the_names_that_differ(found, tmp_path):
    observatories.write_observatories(tmp_path, found)
    files = tmp_path / "nomenclature" / "observatories"

    def read(name: str) -> dict:
        return orjson.loads(gzip.decompress((files / name).read_bytes()))

    index = read("__global__.json.gz")
    assert index["places"]["palomar"]["asteroids"]["by_year"] == {"1960": 2, "2002": 1}
    assert index["objects"][VOYAGER_2] == "Voyager 2"
    assert read("fr.json.gz") == {"places": {"palomar": "Mont Palomar"}, "objects": {}}
