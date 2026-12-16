"""The pass rows of a galaxy, star-cluster or nebula catalogue.

A reader stages its rows (`staged`) with two extra columns: the names of each
row for SIMBAD's identifiers and the row's own name. `finish` links the names
through SIMBAD (`Idents.link`) and names each row with SIMBAD's main
identifier where the row links, else with its own name. Readers check
`z_frame` as they stage, so a bad frame fails before any pass runs.
"""

import gzip
import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar.engine import MATCH_FIELDS, Source
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.idents import Idents, Linked
from space_map_data.extrasolar.galaxies.sources.surveys import TWIN_RADIUS
from space_map_data.extrasolar.galaxies.tree import check_frames
from space_map_data.extrasolar.match import GalaxyMatcher
from space_map_data.extrasolar.sources.simbad import GENITIVE, GREEK, NOMINATIVE
from space_map_data.extrasolar.tables import (
    BLACK_HOLE_MASS,
    EXTENDED,
    GALAXY_GROUP,
    METADATA,
    POPULATION,
    REDSHIFT,
    ULX,
    merge_rank,
)
from space_map_data.utils.arrays import floats

logger = logging.getLogger(__name__)

NAMES = "names"
OWN_NAME = "own_name"
GALAXY_CLASS = "galaxy"
GROUP_CLASS = "galaxy group"
# The match columns that a catalogue row can give.
_MATCH_COLUMNS = (
    "catalogue_id",
    "mint",
    "match_ra",
    "match_dec",
    "match_error",
    "match_size",
    "claims",
    "links",
    "twins",
    "match_z",
    "match_axis_ratio",
    "match_position_angle",
    "match_z_limit",
    "match_z_limit_rank",
)
_MATCH = {column.name: column for column in MATCH_FIELDS}
# A row's redshift: its match value and every column of the Redshift group.
REDSHIFT_COLUMNS = ("match_z", "z", "z_error", "z_frame", "z_technique")
# arcsec. The position error of a galaxy centre in the Local Volume
# catalogues, and the matcher of their rows. Two catalogues put one galaxy's
# centre within 30″ for 94% and within 45″ for 96% of the galaxies that
# SIMBAD links. The matcher's radius is then 42″. Two galaxies of one
# catalogue sit that close in 0.5% of the rows.
MATCH_ERROR = 10.0
# arcsec. Past this position error the position does not identify a galaxy,
# so a pair also needs two redshifts that agree.
BLIND_ERROR = 300.0
# The share of a galaxy's extent that two catalogues put its centre apart.
# LVG's centres of Ursa Minor and the Sagittarius dwarf sit at 0.09 and 0.08
# of their LVG radius from LVDB's, and HECATE's of Ursa Major I at 0.16 of
# its LVDB extent. Past the matcher's radius, 0.25 and 0.5 pair the same
# three rows of LVDB, LVG, HECATE and Cosmicflows-4, and no two galaxies.
EXTENT_SHARE = 0.25
MATCHER = GalaxyMatcher(
    n_sigma=3.0,
    reach=MATCH_ERROR,
    blind_error=BLIND_ERROR,
    extent_share=EXTENT_SHARE,
)
# SIMBAD's prefix of a name, and the spaces that pad its identifiers.
_SIMBAD_NAME = re.compile(r"^NAME\s+")
_SPACES = re.compile(r"\s+")
# The separators of the parts of a sexagesimal angle.
_SEXAGESIMAL = re.compile(r"[:\s]+")
# The catalogues whose designation of a galaxy names a group after it, as
# SIMBAD spells them: Messier, NGC, IC, UGC, UGCA, Markarian, ESO, MCG, CGCG
# and Zwicky (Z). Survey designations (2MASX, SDSS, WISEA, NVSS, 6dF ...)
# name no group.
GROUP_NAMING_CATALOGUES = (
    "M",
    "NGC",
    "IC",
    "UGC",
    "UGCA",
    "Mrk",
    "ESO",
    "MCG",
    "CGCG",
    "Z",
)
_GROUP_NAMING = re.compile(rf"^(?:{'|'.join(GROUP_NAMING_CATALOGUES)})\s*[-+]?\d")
# HyperLEDA's number of a galaxy. SIMBAD writes it `LEDA N`, HyperLEDA and
# the group catalogues `PGC N`.
_PGC_NUMBER = re.compile(r"^(?:PGC|LEDA)\s*0*(\d+)$")
GROUP, ASSOCIATION = "Group", "Association"
# Catalogues whose numbers SIMBAD writes with no zero padding. A catalogue
# such as HyperLEDA or NED pads them ("NGC 0296") or writes no space
# ("PGC3115147").
_UNPADDED = re.compile(r"^(NGC|IC|UGC|UGCA|PGC|LEDA|AGC|Mrk)\s*0*(\d+)([A-Za-z]?)$")
_UNPADDED_ESO = re.compile(r"^ESO\s*0*(\d+)[-\s]0*(\d+)([A-Za-z]?)$")
# An acronym with no space before the J of its coordinates ("SDSSJ025957.65").
_SURVEY_J = re.compile(r"^(\d?[A-Z]{2,}[A-Z\d]*?)J(\d{4})")
# A Greek letter (a symbol, a word or SIMBAD's abbreviation) before a
# constellation abbreviation or genitive, as in "beta Pic Moving Group".
_GREEK_NAMES = list(GREEK.values())
_GREEK_OF = {
    **{key.rstrip(".").casefold(): name for key, name in GREEK.items()},
    **{name.casefold(): name for name in _GREEK_NAMES},
    **dict(zip("αβγδεζηθικλμνξοπρστυφχψω", _GREEK_NAMES)),
}
_GENITIVE_OF = {**GENITIVE, **{name: name for name in GENITIVE.values()}}
_BAYER = re.compile(
    r"(?<![^\W\d_])(?P<letter>(?i:{}))(?P<index>\d{{0,2}}) (?P<con>{})(?![^\W\d_])".format(
        "|".join(sorted(_GREEK_OF, key=len, reverse=True)),
        "|".join(sorted(_GENITIVE_OF, key=len, reverse=True)),
    )
)
# SIMBAD's upper-case short form of a supercluster's name ("AQR A SUPERCL",
# "SUPERCL UMA"). SIMBAD cuts a name at 30 characters, so the word can end
# anywhere ("PISCIS-AUSTINUS SUPERCLUS").
_SUPERCLUSTER = re.compile(
    r"^(?:SUPERCL\s+)?(?P<body>[^a-z]+?)(?:\s+SUPERC[A-Z]*\.?)?$"
)
_NOMINATIVE_OF = {key.upper(): name for key, name in NOMINATIVE.items()}


def schema(source: Source) -> pa.Schema:
    """The match columns and the columns of every group that lists the
    source."""
    return pa.schema(
        [
            *(_MATCH[name] for name in _MATCH_COLUMNS),
            *(
                column
                for table in (
                    METADATA,
                    REDSHIFT,
                    POPULATION,
                    GALAXY_GROUP,
                    EXTENDED,
                    BLACK_HOLE_MASS,
                    ULX,
                )
                for group in table.groups_of(source.name)
                for column in group.columns
            ),
        ]
    )


def read_lines(path: Path) -> list[str]:
    """The lines of a text file that hold more than spaces, gzip for `.gz`."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="ascii") as file:
        return [line.rstrip("\n") for line in file if line.strip()]


def texts(lines: Sequence[str], start: int, end: int) -> list[str]:
    """The field at 1-based inclusive bytes of each line, without spaces."""
    return [line[start - 1 : end].strip() for line in lines]


def numbers(lines: Sequence[str], start: int, end: int) -> np.ndarray:
    """The field at 1-based inclusive bytes of each line, NaN when blank."""
    return np.array(
        [float(text) if text else np.nan for text in texts(lines, start, end)]
    )


def integers(lines: Sequence[str], start: int, end: int) -> np.ndarray:
    return np.array([int(text) for text in texts(lines, start, end)], np.int64)


def degrees(text: str, hours: bool) -> float:
    """The degrees of a sexagesimal angle, its parts apart by colons or
    spaces; NaN for none."""
    if not text.strip():
        return np.nan
    sign = -1.0 if text.lstrip().startswith("-") else 1.0
    a, b, c = (float(v) for v in _SEXAGESIMAL.split(text.strip().lstrip("+-")))
    return sign * (a + b / 60 + c / 3600) * (15 if hours else 1)


def redshift(velocity: np.ndarray) -> np.ndarray:
    """z of a velocity cz in km/s."""
    return np.asarray(velocity, float) / C


def modulus_error(lower: np.ndarray, upper: np.ndarray) -> np.ndarray:
    """The mean of two error bars, or the one that a row gives."""
    return np.where(
        np.isnan(lower), upper, np.where(np.isnan(upper), lower, (lower + upper) / 2)
    )


def staged(
    source: Source,
    columns: Mapping[str, Sequence | np.ndarray | pa.Array],
    names: Sequence[Sequence[str]] | pa.Array | None,
    own_names: Sequence[str | None] | pa.Array | None,
) -> pa.Table:
    """The rows of `source` from `columns`, null where a column is not given.
    `names` and `own_names` are those of each row, or none for a source
    without a name group."""
    target = schema(source)
    n = len(next(iter(columns.values())))
    unknown = set(columns) - set(target.names)
    if unknown:
        raise ValueError(f"{source.name}: no such columns {sorted(unknown)}")
    arrays = [
        pa.array(columns[f.name], f.type, from_pandas=True)
        if f.name in columns
        else pa.nulls(n, f.type)
        for f in target
    ]
    table = pa.Table.from_arrays(arrays, schema=target)
    if "z_frame" in target.names:
        check_frames(table["z_frame"], f"{source.name}: ")
    if names is not None:
        table = table.append_column(NAMES, pa.array(names, pa.list_(pa.string())))
        table = table.append_column(OWN_NAME, pa.array(own_names, pa.string()))
    return table


def main_id(name: str | None) -> str | None:
    """SIMBAD's main identifier as a name: no `NAME` prefix, single spaces."""
    if name is None:
        return None
    return _SPACES.sub(" ", _SIMBAD_NAME.sub("", name)).strip() or None


def display_name(name: str | None) -> str | None:
    """A catalogue name in one style. Designations of _UNPADDED catalogues
    have no zero padding, a survey acronym has a space before its J, a Greek
    letter before a constellation is spelled out as in a star's Bayer name
    ("Beta Pictoris Moving Group"), and SIMBAD's upper-case supercluster form
    is in words ("Aquarius A Supercluster"). Other names stay as they are."""
    if not name:
        return name
    if found := _UNPADDED.fullmatch(name):
        return f"{found[1]} {found[2]}{found[3]}"
    if found := _UNPADDED_ESO.fullmatch(name):
        return f"ESO {found[1]}-{found[2]}{found[3]}"
    name = _SURVEY_J.sub(r"\1 J\2", name)
    name = _BAYER.sub(_bayer, name)
    if "SUPERC" in name and (found := _SUPERCLUSTER.fullmatch(name)):
        body = "-".join(
            " ".join(_NOMINATIVE_OF.get(w, _word(w)) for w in part.split())
            for part in found["body"].split("-")
        )
        return f"{body} Supercluster"
    return name


def _word(word: str) -> str:
    return word.capitalize() if word.isalpha() and len(word) > 1 else word


def _bayer(found: re.Match) -> str:
    # The regex matches without case in its own way: "İota" matches "iota",
    # but its casefold is no key.
    letter = _GREEK_OF.get(found["letter"].casefold())
    if letter is None:
        return found[0]
    index = str(int(found["index"])) if found["index"] else ""
    return f"{letter}{index} {_GENITIVE_OF[found['con']]}"


def group_name(galaxy: Sequence[str | None], kind: str = GROUP) -> str | None:
    """The name of a group after its brightest galaxy, as the literature
    names groups ("NGC 4697 Group"), or of an association of groups for the
    `kind` ASSOCIATION ("M 81 Association", Kourkchi & Tully 2017). `galaxy`
    holds the names of that galaxy: SIMBAD identifiers or catalogue names.
    The first that is a common name (`NAME`) or a designation of one of
    GROUP_NAMING_CATALOGUES names the group. With none, the galaxy's PGC
    number does, in SIMBAD's spelling ("LEDA 1181248 Group")."""
    names = [(given, name) for given in galaxy if given and (name := main_id(given))]
    for given, name in names:
        if _SIMBAD_NAME.match(given) or _GROUP_NAMING.match(name):
            return f"{name} {kind}"
    for _, name in names:
        if found := _PGC_NUMBER.fullmatch(name):
            return f"LEDA {found[1]} {kind}"
    return None


def radius(mpc: np.ndarray, definition: str) -> dict[str, object]:
    """The `radius` (pc) and `radius_definition` columns of a catalogue's
    radii in Mpc. A radius of 0 or none gives none."""
    mpc = np.asarray(mpc, float)
    if zero := int((mpc == 0).sum()):
        logger.info(
            "%s radius: %d of %d are 0 and give none", definition, zero, mpc.size
        )
    found = np.where(mpc > 0, mpc * distance.PC_PER_MPC, np.nan)
    return {
        "radius": found,
        "radius_definition": [None if np.isnan(r) else definition for r in found],
    }


# The definitions of a galaxy's `diameter`: the major axis at the isophote of
# 25 mag/arcsec² in B (D25), in r, or of 26.5 in B (Holmberg); the LVG's
# size of a dwarf at a level fainter than the Holmberg isophote; 2MASS's total
# diameter in Ks, out to where its light profile is extrapolated; twice the
# half-light radius along the major axis.
D25 = "d25"
D25_R = "d25-r"
HOLMBERG = "holmberg"
BELOW_HOLMBERG = "below-holmberg"
TOTAL_KS = "total-ks"
HALF_LIGHT = "half-light"


def diameter(arcmin: np.ndarray, definition: str | np.ndarray) -> dict[str, object]:
    """The `diameter` (arcmin) and `diameter_definition` columns, a definition
    for each row or one for all. A row with no diameter has none."""
    arcmin = np.asarray(arcmin, float)
    defined = np.isfinite(arcmin)
    names = np.full(arcmin.shape, None, object)
    names[defined] = np.broadcast_to(np.asarray(definition, object), arcmin.shape)[
        defined
    ]
    return {"diameter": arcmin, "diameter_definition": names}


def is_designation(identifier: str) -> bool:
    """Whether a SIMBAD identifier is a catalogue designation: it has no
    `NAME` prefix, or it is SIMBAD's upper-case short form of a name
    ("NAME SUPERCL UMA")."""
    name = _SIMBAD_NAME.sub("", identifier)
    return name == identifier or not any(c.islower() for c in name)


def link(source: str, rows: pa.Table, idents: Idents) -> Linked:
    """The SIMBAD object and links of each staged row of `source`."""
    return idents.link(
        source,
        rows["catalogue_id"].to_pylist(),
        rows[NAMES].combine_chunks(),
        floats(rows, "match_ra"),
        floats(rows, "match_dec"),
        floats(rows, "match_size"),
    )


def finish(
    source: Source,
    rows: pa.Table,
    idents: Idents,
    linked: Linked | None = None,
    star_z: np.ndarray | None = None,
) -> pa.Table:
    """The pass rows of `source`: SIMBAD links and the name of each row,
    without the staging columns. `linked` is `link(source.name, rows,
    idents)` when not given. A row that SIMBAD calls a star mints nothing and
    claims nothing, so it is left out.

    `star_z` marks the rows whose redshift is that of a star spectrum on
    their centre (`sdss.Spectra.share_velocity`). Such a row loses its
    redshift. It still mints when SIMBAD types it as a galaxy, else it is
    left out. Only another source's redshift or distance can place it. Its
    match error is at most `surveys.TWIN_RADIUS`, the reach of the star
    spectrum: with no redshift, a 10″ error joined survey galaxies up to 30″
    away (all 4 survey joins in the regions of the 7a fixes run).

    A row with a measured distance gives the largest redshift that it allows
    (`match_z_limit`, `distance.redshift_limit`) and the rank of the
    distance in Redshift's merge (`match_z_limit_rank`, `merge_rank`)."""
    linked = link(source.name, rows, idents) if linked is None else linked
    if "distance_modulus" in rows.column_names:
        rank = merge_rank(REDSHIFT, "measured_distance", source.name, rows)
        limit = distance.redshift_limit(
            floats(rows, "distance_modulus"),
            floats(rows, "distance_modulus_error"),
            rows["measured_distance_method"],
        )
        for name, values in (
            ("match_z_limit", np.where(np.isfinite(rank), limit, np.nan)),
            ("match_z_limit_rank", rank),
        ):
            rows = rows.set_column(
                rows.schema.get_field_index(name),
                name,
                pa.array(values, pa.float32(), from_pandas=True),
            )
    left_out = linked.star.copy()
    if star_z is not None and star_z.any():
        galaxy = (linked.oid > 0) | linked.conflict
        rows = _without_redshift(rows, star_z & galaxy)
        left_out |= star_z & ~galaxy
        ids = rows["catalogue_id"]
        for kept, text in ((True, "mint without it"), (False, "mint nothing")):
            at = np.flatnonzero(star_z & (galaxy == kept) & ~linked.star)
            for row_id in ids.take(at).to_pylist():
                idents.events.add(
                    f"{source.name}: rows with the redshift of a star spectrum on"
                    f" their centre {text}",
                    row_id,
                )
        idents.events.log(logger)
    hit = np.flatnonzero(linked.oid)
    names = rows[OWN_NAME].to_pylist()
    for at, found in zip(hit.tolist(), idents.main_ids(linked.oid[hit])):
        names[at] = main_id(found) or names[at]
    names = [display_name(name) for name in names]
    out = rows.drop_columns([NAMES, OWN_NAME])
    out = out.set_column(out.schema.get_field_index("links"), "links", linked.links)
    if "name" in out.column_names:
        out = out.set_column(
            out.schema.get_field_index("name"), "name", pa.array(names, pa.string())
        )
    if linked.star.any():
        logger.warning(
            "%s: %d rows are SIMBAD stars, so they mint nothing, e.g. %s",
            source.name,
            int(linked.star.sum()),
            ", ".join(
                str(rows["catalogue_id"][int(at)])
                for at in np.flatnonzero(linked.star)[:5]
            ),
        )
    return out.filter(pa.array(~left_out))


def _without_redshift(rows: pa.Table, at: np.ndarray) -> pa.Table:
    """The rows with no redshift at `at`, for matching and in Redshift, and
    a match error of at most TWIN_RADIUS there."""
    mask = pa.array(at)
    error = floats(rows, "match_error")
    rows = rows.set_column(
        rows.schema.get_field_index("match_error"),
        "match_error",
        pa.array(np.where(at, np.fmin(error, TWIN_RADIUS), error), pa.float32()),
    )
    for name in REDSHIFT_COLUMNS:
        if name in rows.column_names:
            column = rows[name].combine_chunks()
            rows = rows.set_column(
                rows.schema.get_field_index(name),
                name,
                pc.if_else(mask, pa.nulls(len(column), column.type), column),
            )
    return rows
