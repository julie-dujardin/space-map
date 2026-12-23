"""The pass of a nebula catalogue.

A reader stages its rows (`Staged`): the pass rows with their names
(`galaxies/sources/rows.py`), the point, extent and class that the matcher
compares, the id that the catalogue gives each row in another catalogue,
and the host galaxy that it names. A row whose `mint` column is false may
only join a nebula.

`NebulaCatalogue.match` links the names through SIMBAD and matches the rows
to the nebulae of the catalogues before (`NebulaMatcher`), in up to three
calls: the rows that may mint, then those that may not, then the parts of
other rows. So a row that may not mint takes only a nebula that no other
row of the catalogue reaches, and a part never takes its whole's nebula.
The ingest matches every catalogue before it takes the batches
(`ingest.match`).

`NebulaCatalogue.batches` makes each matched row claim the first id of its
nebula, staged at that nebula's point. A row keeps its SIMBAD link only when
no other nebula holds that object. A LEFT row holds no nebula: it links and
mints nothing, so it gets no ID. The host of a row is the one that its
catalogue names, else the Milky Way.

The classes are those of `match`: a catalogue of one class gives it to
every row; a list of bright nebulae of any kind gives the generic `nebula`.
A candidate row (`status`) can take the class of a row that joins its
nebula (`NebulaMatcher.settled`).
"""

import gzip
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from astropy import units as u
from astropy.coordinates import SkyCoord

from space_map_data.constants.galaxies.literature import MILKY_WAY
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import NEBULA_FAMILIES, Idents, Linked
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.tree import Parents, parent_links
from space_map_data.extrasolar.match import NEBULA_KIND
from space_map_data.extrasolar.nebulae.match import (
    LEFT,
    CrossId,
    Matched,
    NebulaMatcher,
    Sky,
)
from space_map_data.extrasolar.sources.galaxies import GALAXY_LIST
from space_map_data.extrasolar.tables import CROSS_ID, EXTENDED_TABLE
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "nebulae"
ARCSEC_PER_DEG = 3600.0
PC_PER_KPC = 1000.0


def source(name: str, catalogue: str, release: str) -> Source:
    """A nebula catalogue: home Extended, matched by `NebulaMatcher`."""
    return Source(
        name=name,
        catalogue=catalogue,
        release=release,
        home=EXTENDED_TABLE,
        kind=NEBULA_KIND,
    )


def read_lines(path: Path, encoding: str = "latin-1") -> list[str]:
    """The lines of a fixed-width file that hold more than spaces, gzip for
    `.gz`."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding=encoding) as file:
        return [line.rstrip("\n") for line in file if line.strip()]


def field_of(line: str, start: int, end: int) -> str:
    """The text at 1-based inclusive bytes, without spaces."""
    return line[start - 1 : end].strip()


def number(text: str, blank: str | None = None) -> float:
    """A float of a field, NaN for a blank or for the catalogue's `blank`."""
    return np.nan if not text or text == blank else float(text)


def numbers(lines: Sequence[str], start: int, end: int, blank: str | None = None):
    return np.array([number(field_of(line, start, end), blank) for line in lines])


def sexagesimal(hours: float, minutes: float, seconds: float) -> float:
    """Degrees of a positive sexagesimal angle; NaN parts count as 0."""
    return float(np.nansum([hours, minutes / 60, seconds / 3600]))


def icrs_of(
    lon: np.ndarray, lat: np.ndarray, frame: str, equinox: str | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """ICRS ra and dec in deg of positions in deg: Galactic, or equatorial of
    FK4 at a Besselian `equinox`."""
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    if frame == "galactic":
        coords = SkyCoord(l=lon * u.deg, b=lat * u.deg, frame=frame)
    else:
        coords = SkyCoord(ra=lon * u.deg, dec=lat * u.deg, frame=frame, equinox=equinox)
    found = coords.icrs
    return np.asarray(found.ra.deg, float), np.asarray(found.dec.deg, float)


def area_radius(area_deg2: np.ndarray) -> np.ndarray:
    """deg. The radius of a circle of the area."""
    return np.sqrt(np.asarray(area_deg2, float) / np.pi)


class Staged(NamedTuple):
    """A catalogue's rows, staged."""

    # `rows.staged` rows: pass columns and the staging name columns.
    rows: pa.Table
    sky: Sky
    # An id that the catalogue gives the row in another catalogue.
    claims: list[CrossId | None]
    # The host galaxy that the catalogue names, None for the Milky Way.
    hosts: list[CrossId | None]
    # The first name of the row that the catalogue calls the row a part of.
    wholes: list[str | None]
    # The common names of the row, among its names (`NebulaMatcher.match`).
    common: list[list[str]]

    def take(self, at: np.ndarray) -> Staged:
        rows_ = at.tolist()
        return Staged(
            self.rows.take(at),
            self.sky.take(at),
            [self.claims[i] for i in rows_],
            [self.hosts[i] for i in rows_],
            [self.wholes[i] for i in rows_],
            [self.common[i] for i in rows_],
        )


def staged(
    source_: Source,
    ids: Sequence[str],
    ra: np.ndarray,
    dec: np.ndarray,
    radius: np.ndarray,
    error: float | np.ndarray,
    nebula_class: str | Sequence[str],
    columns: dict[str, object],
    names: Sequence[Sequence[str]],
    hosts: Sequence[CrossId | None] | None = None,
    wholes: Sequence[str | None] | None = None,
    common: Sequence[Sequence[str]] | None = None,
) -> Staged:
    """The staged rows: the match columns from the point (deg), the extent
    (deg, NaN where unknown), the position error (deg) and the class, and
    the Extended and Metadata `columns`. A row's first name is its own."""
    n = len(ids)
    found = Sky.of(ra, dec, radius, error, nebula_class)
    table = rows.staged(
        source_,
        {
            "catalogue_id": list(ids),
            "mint": np.ones(n, bool),
            "match_ra": found.ra,
            "match_dec": found.dec,
            "match_error": found.error * ARCSEC_PER_DEG,
            "match_size": found.radius * ARCSEC_PER_DEG,
            "class": found.classes.tolist(),
            "ra": found.ra,
            "dec": found.dec,
            **columns,
        },
        [list(name) for name in names],
        [name[0] if name else None for name in names],
    )
    return Staged(
        table,
        found,
        [None] * n,
        list(hosts) if hosts else [None] * n,
        list(wholes) if wholes else [None] * n,
        [list(c) for c in common] if common else [[] for _ in range(n)],
    )


@dataclass
class NebulaCatalogue:
    """A nebula catalogue as a pass of the galaxy ingest. A reader gives
    `source` and `stage`."""

    source: Source
    matcher: NebulaMatcher = field(default_factory=NebulaMatcher)
    families: frozenset[str] = NEBULA_FAMILIES
    # The classes kept apart from the rows, both ways (`NebulaMatcher._kept_apart`).
    apart: frozenset[str] = frozenset()
    # A row whose names or point reach a nebula that another row holds mints
    # nothing.
    claiming: bool = False
    matched: Matched | None = None
    _linked: Linked | None = None
    _staged: Staged | None = None

    def stage(self) -> Staged:
        raise NotImplementedError

    def staged(self) -> Staged:
        """The staged rows that have a position."""
        if self._staged is None:
            given = self.stage()
            placed = np.isfinite(given.sky.ra) & np.isfinite(given.sky.dec)
            if not placed.all():
                logger.warning(
                    "%s: %d rows have no position and are left out: %s",
                    self.source.name,
                    int((~placed).sum()),
                    given.rows["catalogue_id"].filter(pa.array(~placed)).to_pylist(),
                )
            self._staged = given.take(np.flatnonzero(placed))
        return self._staged

    def names(self) -> pa.Array:
        return pc.list_flatten(self.staged().rows[rows.NAMES]).combine_chunks()

    def match(self, idents: Idents) -> None:
        """Link the rows through SIMBAD and match them to the nebulae of the
        catalogues before: the rows that may mint, then the rest, then the
        parts of other rows."""
        staged_ = self.staged()
        table = staged_.rows
        self._linked = rows.link(self.source.name, table, idents)
        ids = table["catalogue_id"].to_pylist()
        names = table[rows.NAMES].combine_chunks()
        mints = table["mint"].to_numpy(zero_copy_only=False)
        part = np.array([w is not None for w in staged_.wholes], bool)
        first = [given[0] if given else None for given in names.to_pylist()]
        flat = [[name] for names in staged_.common for name in names]
        objects = iter(idents.objects(pa.array(flat, pa.list_(pa.string())))[0])
        common = [{name: int(next(objects)) for name in c} for c in staged_.common]
        calls = [
            at
            for at in (
                np.flatnonzero(mints & ~part),
                np.flatnonzero(~mints & ~part),
                np.flatnonzero(part),
            )
            if at.size
        ] or [np.arange(len(ids))]
        found = [
            self.matcher.match(
                (self.source.catalogue, self.source.release),
                [ids[i] for i in at.tolist()],
                names.take(at),
                self._linked.oid[at],
                [staged_.claims[i] for i in at.tolist()],
                staged_.sky.take(at),
                self.apart,
                mints[at],
                self.claiming,
                {first[i]: w for i in at.tolist() if (w := staged_.wholes[i])},
                [common[i] for i in at.tolist()],
            )
            for at in calls
        ]
        self.matched = found[0] if len(found) == 1 else Matched.of_calls(found, calls)

    def batches(self, idents: Idents) -> list[pa.Table]:
        """The pass rows, once every catalogue of the matcher has matched."""
        matched, linked = self.matched, self._linked
        if matched is None or linked is None:
            raise ValueError(f"{self.source.name}: batches before match")
        table = self.staged().rows
        foreign = matched.foreign_oid
        if foreign.any():
            logger.info(
                "%s: %d rows link a SIMBAD object of another nebula, so they"
                " link nothing",
                self.source.name,
                int(foreign.sum()),
            )
        # A LEFT row links and mints nothing, so the engine keeps none.
        left = matched.how == LEFT
        unlinked = foreign | left
        linked = replace(
            linked,
            oid=np.where(unlinked, 0, linked.oid),
            links=pc.if_else(pa.array(unlinked), None, linked.links),
        )
        claims = pa.array(
            [
                None if claim is None else [dict(zip(CROSS_ID.names, claim))]
                for claim in matched.claims
            ],
            pa.list_(CROSS_ID),
        )
        table = table.set_column(
            table.schema.get_field_index("claims"), "claims", claims
        )
        table = table.set_column(
            table.schema.get_field_index("mint"),
            "mint",
            pc.and_(table["mint"], pa.array(~left)),
        )
        for name, values in (("match_ra", matched.ra), ("match_dec", matched.dec)):
            at = table.schema.get_field_index(name)
            table = table.set_column(at, name, pa.array(values, pa.float64()))
        if "status" in table.column_names:
            candidate = pc.equal(table["status"], "candidate").fill_null(False)
            given = self.staged().sky.classes
            classes = self.matcher.settled(
                matched.nebula, given, candidate.to_numpy(zero_copy_only=False)
            )
            if changed := int((classes != given).sum()):
                logger.info(
                    "%s: %d candidates take the class of a row that joins them",
                    self.source.name,
                    changed,
                )
                table = table.set_column(
                    table.schema.get_field_index("class"),
                    "class",
                    pa.array(classes.tolist(), pa.string()),
                )
        logger.info("%s: %s", self.source.name, matched.counts())
        return [rows.finish(self.source, table, idents, linked)]

    def parents(self) -> list[Parents]:
        """The host that the catalogue names, else the Milky Way as a
        fallback."""
        staged_ = self.staged()
        own = (self.source.catalogue, self.source.release)
        ids = staged_.rows["catalogue_id"].to_pylist()
        named: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
        for id_, host in zip(ids, staged_.hosts):
            if host is not None:
                children, parents = named.setdefault(host[:2], ([], []))
                children.append(id_)
                parents.append(host[2])
        given = [
            Parents(
                f"{self.source.name} hosts",
                parent_links(own, children, release, parents),
            )
            for release, (children, parents) in named.items()
        ]
        milky_way = parent_links(
            own,
            ids,
            (GALAXY_LIST.catalogue, GALAXY_LIST.release),
            [MILKY_WAY] * len(ids),
        )
        return [*given, Parents(f"{self.source.name} Milky Way", milky_way, True)]
