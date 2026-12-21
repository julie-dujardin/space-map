"""Download manifests — where every manually-staged asset came from.

The bytes (textures, DEMs, meshes) are re-downloadable and stay in the
download dir. The manifests are not: hand-curated source URLs, licences,
attribution and per-file loader overrides (nodata sentinels, longitude
conventions, unit scales) reverse-engineered once, unrecoverable if the
download dir were lost.
"""

from dataclasses import dataclass

_OBSERVER_FIELDS = frozenset({"id", "group", "instrument", "role"})


@dataclass(frozen=True)
class Observer:
    """A spacecraft whose observations an entry is made from.

    `id` is the `Object.id` of one craft, `group` the slug of a constellation
    where the source does not say which members. `instrument` is the one the
    source names. `partial` marks a craft that is one input among others that
    are not spacecraft, such as a compilation that takes its distances from
    Gaia (`role: partial`).
    """

    id: str | None = None
    group: str | None = None
    instrument: str | None = None
    partial: bool = False


def check_observers(entry: dict, where: str) -> tuple[Observer, ...]:
    """The `observers` of a manifest entry."""
    observers = []
    for item in entry.get("observers") or []:
        if not isinstance(item, dict) or set(item) - _OBSERVER_FIELDS:
            raise ValueError(
                f"{where}: an observer has fields {sorted(_OBSERVER_FIELDS)}"
            )
        if ("id" in item) == ("group" in item):
            raise ValueError(f"{where}: an observer has an `id` or a `group`")
        if item.get("role", "partial") != "partial":
            raise ValueError(f"{where}: unknown observer role {item['role']!r}")
        observers.append(
            Observer(
                id=item.get("id"),
                group=item.get("group"),
                instrument=item.get("instrument"),
                partial="role" in item,
            )
        )
    return tuple(observers)
