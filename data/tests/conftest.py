"""Shared test factories and the in-memory database fixtures."""

import itertools
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from space_map_data.constants.nomenclature import observatories
from space_map_data.export.names import ObjectNames
from space_map_data.export.position.elements.celestrak_source import CelesTrakElements
from space_map_data.export.wikidata import WikidataEntity, WikidataEntityCache
from space_map_data.models.object import (
    ElementsScale,
    Horizons,
    Object,
    ObjectType,
    OrbitalSource,
)
from space_map_data.models.object.base import Base

# Kepler-element kwargs the factory accepts as a convenience and routes to the
# correct sub-table relation (or to the celestrak transient overlay attribute).
_KEPLER_KEYS = ("epoch_jd", "a", "e", "i", "om", "w", "ma", "n", "om_dot", "w_dot")

_KEPLER_DEFAULTS: dict[str, Any] = {
    "epoch_jd": 2451545.0,
    "a": 1.0,
    "e": 0.0167,
    "i": 0.0,
    "om": 0.0,
    "w": 0.0,
    "ma": 0.0,
    "n": 0.9856,
    "om_dot": None,
    "w_dot": None,
}


def make_object(**overrides) -> Object:
    """Create an Object with kepler kwargs routed to the sub-table its orbital_source
    reads from: Horizons for spice/None, a transient `_daily_kepler` overlay for
    the Earth-sat sources. SBDB-source tests should set ``obj.sbdb`` themselves."""
    kepler = {k: overrides.pop(k) for k in list(overrides) if k in _KEPLER_KEYS}
    daily_kepler: CelesTrakElements | None = overrides.pop("daily_kepler", None)

    defaults = {
        "id": "naif-399",
        "name": "Earth",
        "object_type": ObjectType.planet,
        "scale": ElementsScale.system,
        "parent_id": "naif-0",
        "orbital_source": OrbitalSource.spice,
    }
    defaults.update(overrides)
    obj = Object(**defaults)

    merged = {**_KEPLER_DEFAULTS, **kepler}
    src = obj.orbital_source

    if src in (OrbitalSource.celestrak, OrbitalSource.spacetrack):
        if daily_kepler is None:
            daily_kepler = {
                "epoch_jd": merged["epoch_jd"],
                "a": merged["a"],
                "e": merged["e"],
                "i": merged["i"],
                "om": merged["om"],
                "w": merged["w"],
                "ma": merged["ma"],
                "n": merged["n"],
                "BSTAR": None,
                "MEAN_MOTION_DOT": None,
                "MEAN_MOTION_DDOT": None,
                "ELEMENT_SET_NO": None,
                "REV_AT_EPOCH": None,
            }
        obj._daily_kepler = daily_kepler
    elif src != OrbitalSource.sbdb:
        # spice / None — populate Horizons sub-table (historical name).
        obj.horizons = Horizons(
            naif_id=obj.naif_id,
            object_id=obj.id,
            JDTDB=merged["epoch_jd"],
            A=merged["a"],
            EC=merged["e"],
            IN_=merged["i"],
            OM=merged["om"],
            W=merged["w"],
            MA=merged["ma"],
            N=merged["n"],
            om_dot=merged["om_dot"],
            w_dot=merged["w_dot"],
        )
    return obj


@pytest.fixture(autouse=True)
def _no_wikidata_downloads(tmp_path, monkeypatch):
    """Keep every `WikidataEntityCache` off the real downloads, which a running
    export can stall for minutes."""
    from space_map_data.export import wikidata

    monkeypatch.setattr(wikidata, "SOURCES_METADATA_DIR", tmp_path / "no-metadata")


@pytest.fixture(autouse=True)
def _anonymous_gaia_archive(monkeypatch):
    """Keep a Gaia account of the environment out of the mocked TAP calls."""
    monkeypatch.delenv("GAIA_USER", raising=False)
    monkeypatch.delenv("GAIA_PASSWORD", raising=False)


@pytest.fixture(autouse=True)
def _isolated_stamp_memo(tmp_path, monkeypatch):
    """Keep content-stamp digests of test files out of the real CACHE_DIR memo."""
    from space_map_data.utils import content_stamp

    monkeypatch.setattr(content_stamp, "_MEMO_PATH", tmp_path / "content_stamps.json")
    monkeypatch.setattr(content_stamp, "_memo", None)
    monkeypatch.setattr(content_stamp, "_dirty", 0)


@pytest.fixture(autouse=True)
def _isolated_spk_segments_memo(tmp_path, monkeypatch):
    """Keep the segments of test kernels out of the real CACHE_DIR memo."""
    from space_map_data.export.position.probes import kernels

    monkeypatch.setattr(kernels, "_SEGMENTS_MEMO_PATH", tmp_path / "spk_segments.json")


@pytest.fixture(autouse=True)
def _isolated_panorama_digests(tmp_path, monkeypatch):
    """Keep what test files measure out of the real CACHE_DIR memos."""
    from space_map_data.export import panoramas

    monkeypatch.setattr(
        panoramas, "_DIGEST_CACHE_PATH", tmp_path / "panorama_digests.json"
    )
    monkeypatch.setattr(
        panoramas, "_HORIZON_CACHE_PATH", tmp_path / "panorama_horizons.json"
    )


_FOLDER_NUMBERS = itertools.count()


@pytest.fixture
def tmp_path(tmp_path: Path) -> Path:
    """A path no other test has had: pytest gives the name of a deleted folder
    out again, and the code caches what it read by path."""
    folder = tmp_path / str(next(_FOLDER_NUMBERS))
    folder.mkdir()
    return folder


@pytest.fixture(scope="session")
def _session_monkeypatch() -> Iterator[pytest.MonkeyPatch]:
    """For what keeps an export off the machine: a module's fixture may export,
    and it runs before any patch of a test."""
    with pytest.MonkeyPatch.context() as patch:
        yield patch


@pytest.fixture(scope="session", autouse=True)
def _isolated_export_removals(tmp_path_factory, _session_monkeypatch):
    """Keep an export off the machine it is tested on: a replaced tree is
    removed by a detached child and never by a unit in the systemd of the
    user, and the scratch of an export into a patched TILES_DIR is not the
    real one, which a running export holds."""
    from space_map_data.export import swap
    from space_map_data.export.extrasolar import build

    _session_monkeypatch.setattr(swap, "_unit", lambda trash: None)
    _session_monkeypatch.setattr(
        build, "EXTRASOLAR_SCRATCH_DIR", tmp_path_factory.mktemp("local") / "scratch"
    )


def removals_done(directory: Path, pattern: str = "*old-*") -> None:
    """Wait for the background removals of the replaced trees in `directory`."""
    deadline = time.monotonic() + 20
    while any(directory.glob(pattern)):
        assert time.monotonic() < deadline, sorted(directory.glob(pattern))
        time.sleep(0.005)


@pytest.fixture(scope="session")
def _empty_stellar_grid(tmp_path_factory):
    """Grid tables that hold no model point, so that no star fits."""
    import numpy as np

    from space_map_data.extrasolar.interiors import grid

    out = tmp_path_factory.mktemp("empty-grid")
    grid.save(
        grid.Tables(np.array([-1.0, 1.0]), np.zeros((2, 2, 2, grid.CHANNELS))), out
    )
    return out


@pytest.fixture(scope="session", autouse=True)
def _no_nebula_shapes(_session_monkeypatch):
    """Keep the export off the shape sources in the downloads, whose fits take
    minutes. A test that needs shapes gives its own."""
    from space_map_data.extrasolar.nebulae.shapes import build

    _session_monkeypatch.setattr(build, "fitted", lambda **_: iter(()))


@pytest.fixture(scope="session", autouse=True)
def _no_stellar_tracks(_empty_stellar_grid, _session_monkeypatch):
    """Keep the export's Interior table off the real MIST tracks and tables,
    which take minutes to build. A test that needs a grid gives its own."""
    from space_map_data.extrasolar.interiors import grid

    _session_monkeypatch.setattr(
        grid, "ready", lambda tracks_dir, root: _empty_stellar_grid
    )


@pytest.fixture
def engine() -> Iterator[Engine]:
    """Fresh in-memory SQLite with the full schema, scoped to one test.

    Closing a session leaves the pooled connection open, so the engine is
    disposed to close it."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as sess:
        yield sess


class EntityStub(WikidataEntityCache):
    """An entity cache that holds the given entities and reads nothing from
    disk. Each kind of lookup finds the same entities."""

    def __init__(self, entities: dict[str, WikidataEntity] | None = None) -> None:
        self.entities = entities or {}

    def get_entity(self, qid: str | None) -> WikidataEntity | None:
        return self.entities.get(qid) if qid else None

    get_referenced = get_feature_entity = get_listed_star = get_entity
    get_feature_type = get_entity


def labelled(labels: dict[str, str]) -> WikidataEntity:
    """An entity with only ``labels``."""
    return WikidataEntity(
        labels=labels, descriptions={}, aliases={}, claims={}, sitelinks={}
    )


@pytest.fixture
def object_names(session: Session) -> ObjectNames:
    """Names from the test database, with no Wikidata entities."""
    return ObjectNames(EntityStub(), session)


@pytest.fixture
def overlay(monkeypatch, tmp_path) -> Iterator[Path]:
    """The path of the overlay of `ground_places`. No file is there."""
    path = tmp_path / "places.yaml"
    monkeypatch.setattr(observatories, "OVERLAY_PATH", path)
    observatories.ground_places.cache_clear()
    yield path
    observatories.ground_places.cache_clear()
