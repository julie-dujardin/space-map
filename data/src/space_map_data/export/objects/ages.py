"""The `ages` list of an object's global bundle: what `constants.body_ages`
holds of the body, each age with the works that it cites."""

from space_map_data.constants.body_ages import AGES, REFERENCES, Age


def ages_block(naif_id: int | None) -> list[dict] | None:
    """The ages of the body, in the order of its entry. None for a body with
    no entry."""
    if naif_id is None or naif_id not in AGES:
        return None
    return [_age(age) for age in AGES[naif_id]]


def _age(age: Age) -> dict:
    out: dict = {"kind": age.kind, "frame": age.frame, "unit": age.unit}
    for name in ("value", "lower", "upper", "feature"):
        field = getattr(age, name)
        if field is not None:
            out[name] = field
    out["references"] = [REFERENCES[key]._asdict() for key in age.references]
    return out
