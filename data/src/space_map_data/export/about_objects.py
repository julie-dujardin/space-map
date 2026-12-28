"""The objects table of `/about/data`: for each kind of object, how many the
export holds, the bytes they take, how many have text of their own in each
language, and where their data comes from.

Every figure is read off the files on disk, so a phase that the export skipped
as unchanged counts for what it left there. A gzip file can hold several
kinds. Its size is split between them by the raw bytes of their entries or rows.

The stars, star systems, planets, galaxies, star clusters and groups of
galaxies of the extrasolar catalogue are those of the census that the
extrasolar export serves
(`export/extrasolar/census.py`).
Their object entries are a part of them, so an entry adds its bytes, text and
sources but not to the count, and it goes to the row of its home table.

The white dwarfs, neutron stars and black holes are a part of the stars, the
star systems and, once their family holds them, the supermassive black holes,
as their family pages count them (published or estimated). Each row names those kinds in `part_of`, and no
sum of the rows adds it. Its sources are its own catalogues among those of the kinds, its
bytes the table of its own, and it counts no text. The X-ray binaries have no
row: they are star systems.
"""

import gzip
import logging
import os
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import numpy as np
import orjson

from space_map_data.constants.providers import ID_TYPES, LANGUAGES
from space_map_data.constants.stars.families import COMPACT_ROOT, MASK_COLUMNS
from space_map_data.export.extrasolar.build import METADATA_FILE, served
from space_map_data.export.extrasolar.census import (
    GALAXY,
    GROUP,
    KIND_OF_HOME,
    NEBULA,
    PLANET,
    STAR,
    STAR_CLUSTER,
    STAR_SYSTEM,
    SUPERMASSIVE_BLACK_HOLE,
)
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.objects.stars import BLACK_HOLE_TYPE, PLANET_ID
from space_map_data.export.objects.stars import PREFIX as STAR_PREFIX
from space_map_data.export.objects.stars import TYPE as STAR_TYPE
from space_map_data.export.position.format import (
    BODY_HEADER_SIZE,
    FORMAT_CHEBYSHEV,
    FORMAT_ELEMENTS,
    FORMAT_PROBES,
    HEADER_SIZE,
    ID_TYPE_ORDINAL,
    OBJECT_TYPE_ORDINAL,
    align8,
    unpack_body_header,
    unpack_chebyshev_header,
    unpack_elements_header,
)
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.tables import (
    BLACKCAT,
    PULSAR_TIMING,
    WATCHDOG,
    WHITE_DWARF_FIT,
)
from space_map_data.models.feature import FeatureSource
from space_map_data.models.object import ObjectType

logger = logging.getLogger(__name__)

WHITE_DWARF, NEUTRON_STAR, BLACK_HOLE = "white_dwarf", "neutron_star", "black_hole"


class Part(NamedTuple):
    """A row whose objects other rows also count. `catalogues` are the census
    sources of the stars and star systems that feed only its objects. A kind
    of `holds` is wholly in the row, with all its sources, once its family
    there has members."""

    family: str
    part_of: tuple[str, ...]
    catalogues: frozenset[str]
    tables: tuple[str, ...]
    holds: tuple[tuple[str, str], ...] = ()


# A pulsar of a resolved binary is the node of its system.
PARTS = {
    WHITE_DWARF: Part(
        "white-dwarf",
        (STAR,),
        frozenset(
            {
                "gentile-fusillo-2021",
                "obrien-2024",
                "vincent-2024",
                "desi-dr1-white-dwarfs",
                "mwdd",
            }
        ),
        (WHITE_DWARF_FIT.slug,),
    ),
    NEUTRON_STAR: Part(
        "neutron-star",
        (STAR, STAR_SYSTEM),
        frozenset(
            {
                "atnf-psrcat",
                "mcgill-magnetars",
                "fast-gpps",
                "freire-gc-pulsars",
                "freire-ns-masses",
                "galactic-msps",
                "cornell-pulsar-parallaxes",
                "fermi-3pc",
                "ioffe-cooling-neutron-stars",
            }
        ),
        (PULSAR_TIMING.slug,),
    ),
    BLACK_HOLE: Part(
        "black-hole",
        (STAR,),
        frozenset({BLACKCAT, "blackcat-2016", WATCHDOG}),
        (),
        ((SUPERMASSIVE_BLACK_HOLE, "supermassive-black-hole"),),
    ),
}

# The rows in the order of the page. A kind that is not listed follows by name.
KINDS = (
    GALAXY,
    GROUP,
    STAR_CLUSTER,
    NEBULA,
    SUPERMASSIVE_BLACK_HOLE,
    STAR,
    STAR_SYSTEM,
    WHITE_DWARF,
    NEUTRON_STAR,
    BLACK_HOLE,
    PLANET,
    "dwarf_planet",
    "moon",
    "asteroid",
    "comet",
    "ring_system",
    "surface_feature",
    "satellite",
    "probe",
    "debris",
    "barycenter",
)

_GLOBAL = "__global__"

# What a body's entry says about its rings. These bytes go to the ring systems.
_RING_KEYS = (
    "has_rings",
    "rings",
    "ring_features",
    "ring_sources",
    "ring_stats",
    "ring_images",
)
_LOCALIZED_RING_KEYS = ("ring_features", "ring_system")

# Blocks whose `sources` cite works by title and URL.
_WORK_BLOCKS = ("atmosphere", "temperatures", "interior", "activity", "radiation")

# A pole or a shape from a paper is a cited work.
_NAMED_FITS = ("occultation", "photometry")
# A size from `constants.body_literature` is a cited work too.
_CITED_SIZES = (*_NAMED_FITS, "literature")
# A mass estimated here credits no one.
_UNCREDITED_MASSES = ("estimate",)
# The source-list key of a `radii_source` or a `mass_source` that differs from it.
_VALUE_SOURCE_KEYS = {
    "astersat": "nsdb",
    "jpl_satellite_physical": "jpl-satellite-physical",
}

_SATCAT_PREFIX = f"{ID_TYPES.NORAD_SATCAT}-"
_SATCAT_ORDINAL = ID_TYPE_ORDINAL[ID_TYPES.NORAD_SATCAT]
_TYPE_BY_ORDINAL = {ordinal: str(kind) for kind, ordinal in OBJECT_TYPE_ORDINAL.items()}


def kind_of(object_type: str, satcat: bool) -> str:
    """The row of an object. An Earth satellite has a NORAD id, a probe the id
    of the probe registry or of a hand-made object."""
    if object_type.startswith("asteroid"):
        return "asteroid"
    if object_type == ObjectType.spacecraft:
        return "satellite" if satcat else "probe"
    return object_type


def catalogue_kind(object_id: str, object_type: str) -> str | None:
    """The row of an entry of the extrasolar catalogue, by the kind of its
    object as the census counts it. A galaxy, a star cluster, a group of
    galaxies, a nebula and a central black hole go by their home table. In
    Point source and System, a node of a star system has the type of its class,
    so a type that is no star's or black hole's is a star system. A held black
    hole is a star. None for an object of the solar system."""
    if not object_id.startswith(STAR_PREFIX):
        return None
    if PLANET_ID.match(object_id):
        return PLANET
    kind = KIND_OF_HOME.get(table_of(int(object_id.removeprefix(STAR_PREFIX))))
    if kind in (GALAXY, STAR_CLUSTER, GROUP, NEBULA, SUPERMASSIVE_BLACK_HOLE):
        return kind
    return STAR if object_type in (STAR_TYPE, BLACK_HOLE_TYPE) else STAR_SYSTEM


def has_own_text(entry: dict) -> bool:
    """True when a localized entry describes the object in its language. Names
    do not count. A missing label falls back to another language."""
    return "description" in entry or "wikipedia" in entry


def _field_bytes(entry: dict, keys: Iterable[str]) -> int:
    """Raw bytes of ``keys`` in ``entry``, with their names."""
    return sum(
        len(orjson.dumps(entry[key])) + len(key) + 4 for key in keys if key in entry
    )


def _entry_bytes(entry_id: str, entry: dict) -> int:
    """Raw bytes of an entry with its id."""
    return len(entry_id) + 3 + len(orjson.dumps(entry))


def _cited(works: set[str], sources: list[dict] | None) -> None:
    for source in sources or ():
        if source.get("url"):
            works.add(source["url"])


def entry_sources(entry: dict, works: set[str]) -> set[str]:
    """Sources of a global entry, by the keys of the object panel's source list.
    The URLs of the works it cites go into ``works``."""
    keys: set[str] = set()
    # Apart from the same archive's catalogue: CelesTrak's SATCAT names many
    # satellites whose orbits are Space-Track's.
    if archive := entry.get("ephemeris_source"):
        keys.add(f"orbit:{archive}")
    refs = entry.get("cross_refs") or {}
    if refs.get("wikidata_qid") or entry.get("wikidata"):
        keys.add("wikidata")
    if refs.get("mpc_designation") or entry.get("mpc_discovery"):
        keys.add("mpc")
    sbdb = entry.get("sbdb")
    if sbdb is not None:
        keys.add("sbdb")
    # The panel credits both catalogues for every Earth satellite.
    if entry.get("celestrak") is not None:
        keys.update(("celestrak", "jonathan"))
    if entry.get("johnston"):
        keys.add("johnston")
    if entry.get("astersat"):
        keys.add("nsdb")
    # A planet's discovery year is Wikidata's.
    if entry.get("discovery_year") is not None and entry["type"] == "moon":
        keys.add("jpl-satellite-discovery")
    if entry.get("color") or (sbdb or {}).get("color"):
        keys.add("truecolortools")
    if entry.get("images"):
        keys.add("commons")
    orientation = entry.get("orientation") or {}
    pole = orientation.get("source", "pck") if orientation else None
    if pole == "lightcurve":
        keys.add("damit")
    elif pole in _NAMED_FITS:
        _cited(works, [orientation.get("reference") or {}])
    elif pole is not None:
        keys.add("pck")
    if entry.get("radii"):
        source = entry["radii_source"]
        if source in _CITED_SIZES:
            _cited(works, [entry.get("radii_reference") or {}])
        else:
            keys.add(_VALUE_SOURCE_KEYS.get(source, source))
    mass = entry.get("mass_source")
    if mass == "literature":
        _cited(works, [entry.get("mass_reference") or {}])
    elif mass is not None and mass not in _UNCREDITED_MASSES:
        keys.add(_VALUE_SOURCE_KEYS.get(mass, mass))
    _cited(works, entry.get("mean_density_volume_references"))
    for taxonomy in (entry.get("interior") or {}).get("taxonomy_sources") or ():
        keys.add(f"taxonomy:{taxonomy}")
    for block in _WORK_BLOCKS:
        _cited(works, (entry.get(block) or {}).get("sources"))
    for age in entry.get("ages") or ():
        _cited(works, age["references"])
    _cited(works, entry.get("position_sources"))
    return keys


class _Tally:
    """What each row adds up, kind by kind."""

    def __init__(self) -> None:
        self.count: Counter[str] = Counter()
        self.detail_bytes: defaultdict[str, float] = defaultdict(float)
        self.position_bytes: defaultdict[str, float] = defaultdict(float)
        self.localized: dict[str, Counter[str]] = {
            lang: Counter() for lang in LANGUAGES
        }
        self.any_localized: defaultdict[str, set] = defaultdict(set)
        self.wikipedia: defaultdict[str, set] = defaultdict(set)
        self.sources: defaultdict[str, Counter[str]] = defaultdict(Counter)
        self.works: defaultdict[str, set[str]] = defaultdict(set)
        self.systems = 0
        self.part_of: dict[str, list[str]] = {}
        # The entries of the extrasolar catalogue, which the census counts.
        self.catalogue_entries: Counter[str] = Counter()

    def text(self, lang: str, kind: str, key, wikipedia: bool) -> None:
        """Count an item that has text of its own in ``lang``."""
        self.localized[lang][kind] += 1
        self.any_localized[kind].add(key)
        if wikipedia:
            self.wikipedia[kind].add(key)

    def row(self, kind: str) -> dict:
        if kind in PARTS:
            return self._part_row(kind)
        sources = self.sources[kind]
        if self.wikipedia[kind]:
            sources["wikipedia"] = len(self.wikipedia[kind])
        position = round(self.position_bytes[kind])
        row: dict = {
            "id": kind,
            "count": self.count[kind],
            "size_bytes": round(self.detail_bytes[kind]) + position,
        }
        if position:
            row["position_bytes"] = position
        row["localized"] = {lang: self.localized[lang][kind] for lang in LANGUAGES}
        row["localized"]["any"] = len(self.any_localized[kind])
        row["sources"] = _ranked(sources)
        if self.works[kind]:
            row["works"] = len(self.works[kind])
        if kind == "ring_system":
            row["systems"] = self.systems
        return row

    def _part_row(self, kind: str) -> dict:
        return {
            "id": kind,
            "count": self.count[kind],
            "size_bytes": round(self.detail_bytes[kind]),
            "part_of": self.part_of[kind],
            "sources": _ranked(self.sources[kind]),
        }


def _ranked(sources: Counter[str]) -> list[dict]:
    """The sources of a row, most objects first."""
    return [
        {"key": key, "objects": objects}
        for key, objects in sorted(
            sources.items(), key=lambda item: (-item[1], item[0])
        )
    ]


def _bundle(path: Path) -> tuple[int, dict]:
    """The gzip size of a bundle, and its entries."""
    packed = path.read_bytes()
    return len(packed), orjson.loads(gzip.decompress(packed))


def _spread(target: defaultdict[str, float], size: int, raw: Counter[str]) -> None:
    """Add ``size`` bytes to ``target`` in the shares of ``raw``."""
    total = raw.total()
    for kind, n in raw.items():
        target[kind] += size * n / total


def _buckets(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json.gz")) if directory.is_dir() else []


def _ring_system(tally: _Tally, entry: dict) -> None:
    """The catalogued rings, gaps and arcs of a body."""
    features = entry["ring_features"]
    tally.systems += 1
    tally.count["ring_system"] += len(features)
    sources = tally.sources["ring_system"]
    sources["wikidata"] += sum(
        1 for feature in features.values() if feature.get("wikidata_qid")
    )
    if entry.get("ring_images"):
        sources["commons"] += len(features)
    _cited(tally.works["ring_system"], entry.get("ring_sources"))


def _scan_objects(objects_dir: Path, tally: _Tally) -> None:
    """The object bundles. The global entries come first because they give
    each id its kind."""
    kinds: dict[str, str] = {}
    for path in _buckets(objects_dir / _GLOBAL):
        size, entries = _bundle(path)
        raw: Counter[str] = Counter()
        for object_id, entry in entries.items():
            in_catalogue = catalogue_kind(object_id, entry["type"])
            kind = in_catalogue or kind_of(
                entry["type"], object_id.startswith(_SATCAT_PREFIX)
            )
            kinds[object_id] = kind
            if in_catalogue is None:
                tally.count[kind] += 1
            else:
                tally.catalogue_entries[kind] += 1
            rings = _field_bytes(entry, _RING_KEYS)
            raw[kind] += _entry_bytes(object_id, entry) - rings
            raw["ring_system"] += rings
            sources = tally.sources[kind]
            for key in entry_sources(entry, tally.works[kind]):
                sources[key] += 1
            if entry.get("ring_features"):
                _ring_system(tally, entry)
        _spread(tally.detail_bytes, size, raw)
    unknown = 0
    for lang in LANGUAGES:
        for path in _buckets(objects_dir / lang):
            size, entries = _bundle(path)
            raw = Counter()
            for object_id, entry in entries.items():
                kind = kinds.get(object_id)
                if kind is None:
                    unknown += 1
                    continue
                rings = _field_bytes(entry, _LOCALIZED_RING_KEYS)
                raw[kind] += _entry_bytes(object_id, entry) - rings
                raw["ring_system"] += rings
                if has_own_text(entry):
                    tally.text(lang, kind, object_id, "wikipedia" in entry)
                # A ring feature has an article when it has a link or an extract.
                for slug, feature in (entry.get("ring_features") or {}).items():
                    if "extract" in feature or "url" in feature:
                        tally.text(lang, "ring_system", (object_id, slug), True)
            _spread(tally.detail_bytes, size, raw)
    if unknown:
        logger.warning("%d localized object entries have no global entry", unknown)


def _element_kinds(buf: bytes) -> Counter[str]:
    """Rows of an elements file by kind. Every row has the same width."""
    header = unpack_elements_header(buf)
    n = header.row_count
    types = np.frombuffer(buf, np.uint8, n, HEADER_SIZE + align8(4 * n))
    satcat = header.id_type == _SATCAT_ORDINAL
    out: Counter[str] = Counter()
    for ordinal, rows in enumerate(np.bincount(types, minlength=256).tolist()):
        if rows:
            out[kind_of(_TYPE_BY_ORDINAL.get(ordinal, "undocumented"), satcat)] += rows
    return out


def _chebyshev_kinds(buf: bytes) -> Counter[str]:
    """Raw bytes of a chebyshev file by kind, body by body."""
    header = unpack_chebyshev_header(buf)
    coeff_size = 8 if header.float64_coeffs else 4
    out: Counter[str] = Counter()
    offset = HEADER_SIZE
    for _ in range(header.body_count):
        body = unpack_body_header(buf, offset)
        size = BODY_HEADER_SIZE + body.segment_count * (
            16 + 3 * body.coeffs_per_axis * coeff_size
        )
        object_type = _TYPE_BY_ORDINAL.get(body.object_type, "undocumented")
        out[kind_of(object_type, body.id_type == _SATCAT_ORDINAL)] += size
        offset += size
    return out


def position_file_bytes(path: Path) -> defaultdict[str, float]:
    """The gzip bytes of a position file, split by kind."""
    packed = path.read_bytes()
    head = zlib.decompressobj(31).decompress(packed, HEADER_SIZE)
    file_format = head[6]
    split: defaultdict[str, float] = defaultdict(float)
    # Its writer gives every record of a probes file the probe id type.
    if file_format == FORMAT_PROBES:
        split["probe"] = len(packed)
        return split
    buf = gzip.decompress(packed)
    if file_format == FORMAT_ELEMENTS:
        raw = _element_kinds(buf)
    elif file_format == FORMAT_CHEBYSHEV:
        raw = _chebyshev_kinds(buf)
    else:
        logger.warning("%s has an unknown position format %d", path, file_format)
        return split
    _spread(split, len(packed), raw)
    return split


def _scan_positions(position_dir: Path, tally: _Tally) -> None:
    files = sorted(position_dir.rglob("*.bin.gz")) if position_dir.is_dir() else []
    # zlib releases the GIL, so threads use all cores.
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        for split in pool.map(position_file_bytes, files, chunksize=16):
            for kind, size in split.items():
                tally.position_bytes[kind] += size


# The provider keys of the credits, by the source of a feature. A telescope's
# entry says where its own facts are from.
_FEATURE_PROVIDERS = {
    FeatureSource.iau: "iau-naming",
    FeatureSource.gcat: "jonathan",
}


def _scan_features(nomenclature_dir: Path, tally: _Tally) -> None:
    """The surface features. A body's label file has one line per feature."""
    if not nomenclature_dir.is_dir():
        return
    kind = "surface_feature"
    for path in nomenclature_dir.rglob("*"):
        if path.is_file():
            target = (
                tally.position_bytes
                if path.parent.name == "positions"
                else tally.detail_bytes
            )
            target[kind] += path.stat().st_size
    for path in sorted((nomenclature_dir / "labels" / "en").glob("*.txt.gz")):
        text = gzip.decompress(path.read_bytes())
        tally.count[kind] += len(text.splitlines())
    sources = tally.sources[kind]
    for path in _buckets(nomenclature_dir / "details" / _GLOBAL):
        for entry in _bundle(path)[1].values():
            credited = (
                _FEATURE_PROVIDERS.get(entry["source"]),
                entry.get("position_source"),
            )
            providers = {key for key in credited if key}
            if entry.get("wikidata_qid"):
                providers.add("wikidata")
            if any(
                image["source_url"].startswith("https://commons.wikimedia.org/")
                for image in entry.get("images") or ()
            ):
                providers.add("commons")
            sources.update(providers)
    for lang in LANGUAGES:
        for path in _buckets(nomenclature_dir / "details" / lang):
            for feature_id, entry in _bundle(path)[1].items():
                if has_own_text(entry):
                    tally.text(lang, kind, feature_id, "wikipedia" in entry)


def _ordered(kinds: Iterable[str]) -> list[str]:
    listed = [kind for kind in KINDS if kind in kinds]
    return listed + sorted(set(kinds) - set(KINDS))


def _served_metadata(extrasolar_dir: Path) -> dict | None:
    """The metadata.json of the extrasolar export below ``extrasolar_dir``,
    None when none is served. It must hold the census."""
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / METADATA_FILE).exists():
            logger.warning("No extrasolar objects: nothing served at %s", root)
            return None
        metadata = ExportReader(root).metadata
    if "objects" not in metadata:
        raise ValueError(
            f"{root / METADATA_FILE} has no census: export it again with"
            " space-map-export --only extrasolar"
        )
    return metadata


def _family_members(metadata: dict) -> dict[str, int]:
    """The published and estimated members of each family of the compact
    tree."""
    return {
        entry["slug"]: entry["published"] + entry["estimated"]
        for entry in metadata.get(MASK_COLUMNS[COMPACT_ROOT]) or ()
    }


def _add_parts(tally: _Tally, metadata: dict, extrasolar_dir: Path) -> None:
    """The rows of `PARTS`, from the family counts, the census of the kinds
    that hold them and the files of their tables. An export without a family
    has no row for it."""
    members = _family_members(metadata)
    root = extrasolar_dir / "v1" / "x"
    for kind, part in PARTS.items():
        if not members.get(part.family):
            continue
        tally.count[kind] = members[part.family]
        census = metadata["objects"]
        held = [of for of, family in part.holds if members.get(family)]
        tally.part_of[kind] = [of for of in (*part.part_of, *held) if of in census]
        # A catalogue of a binary feeds its system's node too.
        for of in dict.fromkeys((*part.part_of, STAR_SYSTEM)):
            fed = census.get(of, {}).get("sources", {})
            for key in part.catalogues & fed.keys():
                tally.sources[kind][key] += fed[key]
        for of in held:
            tally.sources[kind].update(census.get(of, {}).get("sources", {}))
        with served(extrasolar_dir):
            tally.detail_bytes[kind] = sum(
                path.stat().st_size
                for slug in part.tables
                for path in (root / slug).rglob("*")
                if path.is_file()
            )


def _add_census(tally: _Tally, extrasolar_dir: Path) -> None:
    metadata = _served_metadata(extrasolar_dir)
    if metadata is None:
        # The entries stand for their kinds, so that each share has its whole.
        tally.count.update(tally.catalogue_entries)
        return
    for kind, entry in metadata["objects"].items():
        tally.count[kind] += entry["count"]
        tally.detail_bytes[kind] += entry["size_bytes"]
        tally.sources[kind].update(entry["sources"])
    _add_parts(tally, metadata, extrasolar_dir)


def object_rows(out_dir: Path, extrasolar_dir: Path) -> list[dict]:
    """One row for each kind of object in the export at ``out_dir``, with the
    extrasolar export below ``extrasolar_dir``."""
    tally = _Tally()
    _scan_objects(out_dir / "objects", tally)
    _scan_positions(out_dir / "position", tally)
    _scan_features(out_dir / "nomenclature", tally)
    _add_census(tally, extrasolar_dir)
    kinds = {kind for kind, n in tally.count.items() if n} | {
        kind for kind, n in tally.position_bytes.items() if n
    }
    for kind in kinds - set(tally.count):
        logger.warning("Position files hold %s rows that no bundle lists", kind)
    return [tally.row(kind) for kind in _ordered(kinds)]
