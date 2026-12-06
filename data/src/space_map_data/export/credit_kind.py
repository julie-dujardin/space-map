"""What a credit of a stored export is, in its `kind`: the site credits a
catalogue in the scene while its objects draw, and cites a paper on /credits
only. Each credit states it where it is defined."""

from collections.abc import Iterable

# A data set: a catalogue, a database, a survey release or a map.
CATALOGUE = "catalogue"
# A work that is not a data set: a relation, a calibration, a model, a
# measurement, or the papers of a literature table.
PAPER = "paper"
KINDS = (CATALOGUE, PAPER)


def classified(credits: Iterable[dict]) -> list[dict]:
    """`credits` as a list, refused when one has no `kind` of KINDS."""
    out = list(credits)
    unclassified = [c["name"] for c in out if c.get("kind") not in KINDS]
    if unclassified:
        raise ValueError(f"credits with no kind of {KINDS}: {unclassified}")
    return out
