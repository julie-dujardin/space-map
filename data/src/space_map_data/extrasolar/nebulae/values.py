"""The pass of a catalogue that only adds values to the nebulae of others.

Such a catalogue (distances, sizes, brightness) names each of its rows by
the names of another catalogue: a PN G name, a remnant's Galactic name, a
WISE name. It never mints and never matches by position, so it is a source
that is not permanent. `NebulaMatcher.reach` finds the one nebula of the
catalogue's classes that the names of a row reach, after every minting
catalogue has matched. The row claims that nebula's first id and stages at
its point. A row whose names reach no nebula or two is left out. Of the rows
that reach one nebula, the one with the smallest `distance_error` stays, else
the first; and of the rows of one id, the first: the engine takes one row per
id.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import numpy.typing as npt
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import NEBULA_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.tree import PARENTS, Parents
from space_map_data.extrasolar.match import NEBULA_KIND
from space_map_data.extrasolar.nebulae.match import CrossId, NebulaMatcher, Reached
from space_map_data.extrasolar.tables import CROSS_ID, EXTENDED_TABLE

logger = logging.getLogger(__name__)


def source(name: str, catalogue: str, release: str) -> Source:
    """A value catalogue: home Extended, not permanent."""
    return Source(
        name=name,
        catalogue=catalogue,
        release=release,
        home=EXTENDED_TABLE,
        kind=NEBULA_KIND,
        permanent=False,
        labels=True,
    )


class Given(NamedTuple):
    """The rows of a value catalogue."""

    ids: list[str]
    # The names of each row, the most specific first.
    names: list[list[str]]
    # Extended columns.
    columns: Mapping[str, object]


@dataclass
class NebulaValues:
    """A value catalogue as a pass of the galaxy ingest. A reader gives
    `source`, `classes` and `read`."""

    source: Source
    classes: tuple[str, ...]
    matcher: NebulaMatcher = field(default_factory=NebulaMatcher)
    families: frozenset[str] = NEBULA_FAMILIES
    _given: Given | None = None
    _reached: Reached | None = None

    def read(self) -> Given:
        raise NotImplementedError

    def given(self) -> Given:
        if self._given is None:
            self._given = self.read()
        return self._given

    def names(self) -> pa.Array:
        """None: the rows reach their nebulae by the names of other
        catalogues, not through SIMBAD."""
        return pa.array([], pa.string())

    def match(self) -> None:
        """Find each row's nebula, once every minting catalogue has matched."""
        given = self.given()
        reached = self.matcher.reach(given.names, self.classes)
        missed = [i for i, c in zip(given.ids, reached.claims, strict=True) if not c]
        errors = given.columns.get("distance_error")
        error = np.full(len(given.ids), np.nan)
        if errors is not None:
            error = np.array(errors, dtype=float)
        best: dict[CrossId, int] = {}
        shared = []
        for at, claim in enumerate(reached.claims):
            if claim is None:
                continue
            held = best.setdefault(claim, at)
            if held == at:
                continue
            # A stated error beats none; NaN compares false.
            better = error[at] < error[held] or (
                np.isnan(error[held]) and not np.isnan(error[at])
            )
            lost = held if better else at
            if better:
                best[claim] = at
            reached.claims[lost] = None
            shared.append(given.ids[lost])
        seen: set[str] = set()
        twice = []
        for at, (id_, claim) in enumerate(zip(given.ids, reached.claims, strict=True)):
            if claim is not None and id_ in seen:
                reached.claims[at] = None
                twice.append(id_)
            elif claim is not None:
                seen.add(id_)
        self._reached = reached
        logger.info(
            "%s: %d of %d rows reach a nebula, %d reach two",
            self.source.name,
            len(given.ids) - len(missed),
            len(given.ids),
            int(reached.conflict.sum()),
        )
        if missed:
            logger.info(
                "%s: rows that reach no nebula: %s",
                self.source.name,
                ", ".join(missed[:50]),
            )
        if shared:
            logger.info(
                "%s: rows left out for another row of their nebula: %s",
                self.source.name,
                ", ".join(shared),
            )
        if twice:
            logger.info(
                "%s: later rows of an id left out: %s",
                self.source.name,
                ", ".join(twice),
            )

    def batches(self, idents: Idents | None = None) -> list[pa.Table]:
        given, reached = self.given(), self._reached
        if reached is None:
            raise ValueError(f"{self.source.name}: batches before match")
        found = [(i, c) for i, c in enumerate(reached.claims) if c is not None]
        at = [i for i, _ in found]
        claims = pa.array(
            [[dict(zip(CROSS_ID.names, c))] for _, c in found], pa.list_(CROSS_ID)
        )
        columns = {name: _take(values, at) for name, values in given.columns.items()}
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": [given.ids[i] for i in at],
                    "mint": np.zeros(len(at), bool),
                    "match_ra": reached.ra[at],
                    "match_dec": reached.dec[at],
                    "claims": claims,
                    **columns,
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []


def _take(values: object, at: list[int]) -> object:
    if isinstance(values, np.ndarray):
        return values[at]
    if isinstance(values, Sequence) and not isinstance(values, str):
        return [values[i] for i in at]
    return [values] * len(at)


def half_bounds(lower: npt.ArrayLike, upper: npt.ArrayLike) -> np.ndarray:
    """The 1σ error of asymmetric errors: half the span of the bounds."""
    return (np.asarray(lower, float) + np.asarray(upper, float)) / 2


def links_of(
    holders: Sequence[CrossId | None],
    target: tuple[str, str],
    ids: Sequence[str | None],
) -> pa.Table:
    """PARENTS rows from each holder to the id of `target` that its row
    names, where both are known; the first row of a holder wins."""
    seen: set[CrossId] = set()
    keep = []
    for at, (holder, id_) in enumerate(zip(holders, ids, strict=True)):
        if holder is not None and id_ and holder not in seen:
            seen.add(holder)
            keep.append(at)
    child = pa.array(
        [dict(zip(CROSS_ID.names, holders[at] or ())) for at in keep], CROSS_ID
    )
    parent = pa.array(
        [dict(zip(CROSS_ID.names, (*target, ids[at]))) for at in keep], CROSS_ID
    )
    return pa.table([child, parent], schema=PARENTS)
