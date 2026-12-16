"""Write the global per-language label files used for pre-interaction labels.

One ``/v1/labels/{lang}.gz`` is emitted per supported language, listing only
*promoted* bodies — those rendered as individual meshes with labels on first
paint (planets, dwarf planets, stars, barycenters, Lagrange points, curated
extras, every high-accuracy probe, and the moons of any of them).

Format: gzipped UTF-8, one ``{id}\\x1f{name}\\x1f{flags}`` line per object.
The name is the one of the object's page in the language (`export.names`).
It is empty for an object whose only name is its id. The only flag is ``m``
for *minor* (collapsed halo, expands on hover), set for moons with no IAU
name and for probes outside the curated flagship list. The frontend fetches
one file at app start and uses its keys as the authoritative promoted set.

``/v1/labels/x/{lang}.gz`` holds the names of the extrasolar objects in the
language that differ from their global names (`write_extrasolar_labels`).
"""

import gzip
import logging
from collections.abc import Mapping, MutableMapping
from pathlib import Path

from space_map_data.constants.promoted import PROMOTED_EXTRA_IDS, PROMOTED_TYPES
from space_map_data.constants.providers import LANGUAGES
from space_map_data.export.names import Names, by_language
from space_map_data.export.objects.writer import ChunkObjectData
from space_map_data.export.sidecar_io import write_atomic
from space_map_data.models.object import ObjectType
from space_map_data.utils.designations import is_iau_named

logger = logging.getLogger(__name__)

_US = "\x1f"  # ASCII Unit Separator — delimiter between fields


def _promoted_ids(
    all_global: MutableMapping[str, dict],
    cheb_covered_ids: set[str],
    probe_ids: set[str],
    rendered_ids: set[str],
    moon_hosts: dict[str, str],
) -> set[str]:
    """The promoted set: bodies rendered as an individual mesh on first paint.

    Type/curated/probe membership is the *intent* check; ``rendered_ids`` plus
    ``cheb_covered_ids`` is the *capability* check — a body absent from every
    position file can't render in 3D, and promoting it anyway would make the
    renderer retry an unfindable ``getBody`` every frame.

    Chebyshev coverage is deliberately not an intent signal: it decides how
    precisely a body is placed, not whether it is worth showing. A covered body
    that belongs on the map is listed in :data:`PROMOTED_EXTRA_IDS`.

    Moons resolve in a second pass against the finished set, so a satellite is
    promoted exactly where its host is — see :mod:`space_map_data.constants.promoted`.
    """
    promoted: set[str] = set()
    moons: list[str] = []
    # items() decodes a copy. `all_global[id]` keeps the decoded dict in the map.
    for obj_id, entry in all_global.items():
        if obj_id not in rendered_ids and obj_id not in cheb_covered_ids:
            continue
        obj_type = entry.get("type")
        if (
            obj_type in PROMOTED_TYPES
            or obj_id in PROMOTED_EXTRA_IDS
            or obj_id in probe_ids
        ):
            promoted.add(obj_id)
        elif obj_type == ObjectType.moon:
            moons.append(obj_id)
    promoted |= {obj_id for obj_id in moons if moon_hosts.get(obj_id) in promoted}
    return promoted


def _resolve_label(
    obj_id: str, loc: dict | None, glob: dict, probe_ids: set[str]
) -> tuple[str, str]:
    """Return ``(name, flags)`` for one (object, lang) pair.

    The name is the localized one of the object's page, else its global one.
    An object whose only name is its id gets no label. Flags is ``"m"``
    (collapsed halo) for a moon with no IAU name and for a non-flagship
    probe. It keeps them from crowding the map at first paint.
    """
    name = (loc or {}).get("name") or glob["name"]
    if name == obj_id:
        name = ""
    is_minor_moon = glob.get("type") == ObjectType.moon and not is_iau_named(
        glob["name"], glob.get("provisional_designation")
    )
    is_minor_probe = obj_id in probe_ids and obj_id not in PROMOTED_EXTRA_IDS
    return name, "m" if (is_minor_moon or is_minor_probe) else ""


def write_global_labels(
    out_dir: Path,
    all_objects: ChunkObjectData,
    cheb_covered_ids: set[str],
    probe_ids: set[str],
    rendered_ids: set[str],
    moon_hosts: dict[str, str],
) -> None:
    """Write ``/v1/labels/{lang}.gz`` for every supported language.

    Every probe in ``probe_ids`` is promoted, carrying the ``m`` flag unless
    it's a curated flagship. ``cheb_covered_ids`` only widens the capability
    check — chebyshev bodies ship no element row, so their ids never reach
    ``rendered_ids``.

    ``rendered_ids`` excludes bodies present only in object bundles (e.g.
    orbit-less SBDB satellites) — promoting those would make the frontend
    retry an unfindable ``getBody`` every frame.

    ``moon_hosts`` maps each moon to its central body, so a satellite is
    promoted only where its host already is.
    """
    missing_extras = sorted(PROMOTED_EXTRA_IDS - all_objects.global_data.keys())
    if missing_extras:
        logger.warning(
            "PROMOTED_EXTRA_IDS not found in exported objects (typo or filtered out upstream): %s",
            missing_extras,
        )

    promoted_ids = sorted(
        _promoted_ids(
            all_objects.global_data,
            cheb_covered_ids,
            probe_ids,
            rendered_ids,
            moon_hosts,
        )
    )

    unpromoted_cheb = sorted(cheb_covered_ids - set(promoted_ids))
    if unpromoted_cheb:
        logger.warning(
            "Chebyshev covers %d bodies missing from the promoted set — they "
            "render as unnamed meshes with no point-cloud dot behind them. Add "
            "them to PROMOTED_EXTRA_IDS or drop their coverage: %s",
            len(unpromoted_cheb),
            ", ".join(unpromoted_cheb),
        )

    labels_dir = out_dir / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)

    for lang in LANGUAGES:
        lang_data = all_objects.localized_data.get(lang, {})
        lines = []
        named = 0
        minor = 0
        for obj_id in promoted_ids:
            loc = lang_data.get(obj_id)
            glob = all_objects.global_data.get(obj_id, {})
            name, flags = _resolve_label(obj_id, loc, glob, probe_ids)
            if name:
                named += 1
            if flags:
                minor += 1
            lines.append(f"{obj_id}{_US}{name}{_US}{flags}")
        out_file = labels_dir / f"{lang}.gz"
        out_file.write_bytes(gzip.compress("\n".join(lines).encode()))
        logger.info(
            "Wrote %d/%d labels (%d minor) to %s",
            named,
            len(promoted_ids),
            minor,
            out_file,
        )


def write_extrasolar_labels(out_dir: Path, named: Mapping[str, Names]) -> None:
    """Write ``/v1/labels/x/{lang}.gz`` from the names of the extrasolar
    objects by entry id.

    Each file has one ``{id}\\x1f{name}`` line for each object whose name in
    the language differs from its global name. A language with no such name
    has no file.
    """
    labels_dir = out_dir / "labels" / "x"
    found = by_language(named)
    for lang in LANGUAGES:
        out_file = labels_dir / f"{lang}.gz"
        names = found.get(lang)
        if not names:
            out_file.unlink(missing_ok=True)
            continue
        lines = (f"{obj_id}{_US}{name}" for obj_id, name in sorted(names.items()))
        write_atomic(out_file, gzip.compress("\n".join(lines).encode(), mtime=0))
    logger.info(
        "Extrasolar names that differ from the global ones: %s",
        ", ".join(f"{lang}={len(names)}" for lang, names in found.items()) or "none",
    )
