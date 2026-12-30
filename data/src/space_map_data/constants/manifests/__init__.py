"""Download manifests — where every manually-staged asset came from.

The bytes (textures, DEMs, meshes) are re-downloadable and stay in the
download dir. The manifests are not: hand-curated source URLs, licences,
attribution and per-file loader overrides (nodata sentinels, longitude
conventions, unit scales) reverse-engineered once, unrecoverable if the
download dir were lost.
"""

from dataclasses import dataclass

_CREDIT_FIELDS = frozenset({"organisation", "source", "license", "attribution"})
_OBSERVER_FIELDS = frozenset({"id", "group", "instrument", "role"})


def joined_credit(credits: list[dict]) -> dict:
    """One credit for a layer of several works, for the deployed readers that
    know one per layer. It links to the first work."""

    def values(key: str) -> list[str]:
        return list(dict.fromkeys(c[key] for c in credits if c.get(key)))

    return {
        "source": credits[0]["source"],
        "organisation": ", ".join(values("organisation")),
        "license": ", ".join(values("license")) or None,
        "attribution": ". ".join(a.rstrip(".") for a in values("attribution")) or None,
    }


def join_credits(entry: dict, where: str) -> None:
    """Add the joined credit to a manifest entry that lists its `credits`."""
    if "credits" not in entry:
        return
    credits = entry["credits"]
    if not isinstance(credits, list) or len(credits) < 2:
        raise ValueError(f"{where}: `credits` lists two or more works")
    for work in credits:
        if set(work) - _CREDIT_FIELDS or not {"organisation", "source"} <= set(work):
            raise ValueError(
                f"{where}: a credit has an `organisation` and a `source`, and maybe "
                "a `license` and an `attribution`"
            )
    if both := _CREDIT_FIELDS & set(entry):
        raise ValueError(f"{where}: `{min(both)}` is in its `credits`")
    entry.update(joined_credit(credits))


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

    def role(self) -> dict:
        """What it did for the entry, as the export writes it."""
        role: dict = {}
        if self.instrument is not None:
            role["instrument"] = self.instrument
        if self.partial:
            role["partial"] = True
        return role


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
