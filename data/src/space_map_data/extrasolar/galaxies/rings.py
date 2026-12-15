"""The tilted rings of warped galaxy discs, for the level-2 bake (`images.Rings`).

A tilted-ring model fits a disc's HI velocity field in rings, each with its
own position angle and inclination. Where they change with radius, the disc
is warped. The tables come from the LaTeX source of each paper on arXiv
(`galaxy-structure` manifest), one a galaxy (TABLES):

- M 31: Corbelli et al. 2010 (A&A 511, A89), Table 1, at 785 kpc.
- M 33: Kam et al. 2017 (AJ 154, 41), Table 4.
- NGC 300: Westmeier et al. 2011 (MNRAS 410, 2217), Table 2.
- NGC 55: Westmeier et al. 2013 (MNRAS 434, 3511), Table 4.

The bake keeps only how the angles change with radius: the card's own
geometry fixes them at one radius (`images.bake`). A position angle is
continuous along the rings, modulo 180°.
"""

import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.constants.manifests.catalogues import Catalogue, load_catalogues
from space_map_data.extrasolar.galaxies.images import Rings
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

ROOT = SOURCES_CATALOGUES_DIR / "galaxy-structure"
ARCSEC_PER_RADIAN = 180 * 3600 / np.pi
# The licence of every table's paper: none is stated (`galaxy-structure` manifest).
LICENSE = "None stated"
_COMMENT = re.compile(r"(?<!\\)%[^\n]*")
_ENVIRONMENT = re.compile(
    r"\\begin\{(table\*?|deluxetable\*?)\}(.*?)\\end\{\1\}", re.DOTALL
)
_BRACED = r"\{(?:[^{}]|\{[^{}]*\})*\}"
_DATA = re.compile(r"\\startdata|\\begin\{tabular\}" + _BRACED)
_DATA_END = re.compile(r"\\enddata|\\end\{tabular\}")
_RULE = re.compile(
    r"\\(?:hline|tableline|toprule|midrule|bottomrule|smallskip|medskip|bigskip)"
    r"(?![A-Za-z])|\\c(?:line|midrule)(?:\([^)]*\))?\{[^}]*\}|\\noalign" + _BRACED
)
_ROW_END = re.compile(r"\\\\\*?(?:\[[^\]]*\])?")
_MULTICOLUMN = re.compile(r"\\multicolumn\{(\d+)\}" + _BRACED + r"\{")
# Footnote marks: a superscript with no digit (`^a`, `^{\rm b}`, `^\dagger`),
# a note command, or a symbol after the value.
_MARK = re.compile(
    r"\^(?:\{[^{}\d]*\}|\\[A-Za-z]+|[^\d{\\+-])"
    r"|\\(?:tablenotemark|tnote)\{[^{}]*\}|\\footnotemark(?:\[[^\]]*\])?"
    r"|\\(?:dagger|ddagger|star|ast)(?![A-Za-z])|[*†‡]"
)
_MARKUP = re.compile(r"\$|\\[,;:! ]|~|\\(?:rm|mathrm)(?![A-Za-z])|[{}\s]")
_BLANK = {"", "-", "--", "---", r"\nodata", r"\ldots", r"\dots", r"\cdots", "...", "…"}
# A number, then its error: ± or a superscript and a subscript.
_VALUE = re.compile(
    r"([-+]?(?:\d+\.?\d*|\.\d+))"
    r"(?:\\pm[\d.]+|\^\+[\d.]+_-[\d.]+|_-[\d.]+\^\+[\d.]+)?"
)


@dataclass(frozen=True)
class Table:
    """A ring table of a paper: its manifest `key`, the PGC number of the
    galaxy it fits, a phrase of its caption, the cells of one ring (`block`;
    a row can hold rings side by side), and in a ring the cells of the
    radius, the position angle and the inclination. `arcsec` is the arcsec
    of a unit of the radius."""

    key: str
    pgc: int
    caption: str
    block: int
    radius: int
    position_angle: int
    inclination: int
    arcsec: float
    credit: str


TABLES = (
    Table(
        "corbelli-2010",
        2557,
        "parameters of the best fitting",
        8,
        0,
        2,
        1,
        ARCSEC_PER_RADIAN / 785.0,
        "Corbelli et al. 2010",
    ),
    Table(
        "kam-2017",
        5818,
        "Results of the tilted-ring model",
        6,
        0,
        5,
        4,
        60.0,
        "Kam et al. 2017",
    ),
    Table(
        "westmeier-2011",
        3238,
        "Modelling parameters of NGC",
        9,
        0,
        3,
        4,
        1.0,
        "Westmeier et al. 2011",
    ),
    Table(
        "westmeier-2013",
        1014,
        "tilted-ring model fitted to NGC",
        5,
        0,
        3,
        4,
        1.0,
        "Westmeier et al. 2013",
    ),
)


def _cell(text: str) -> float | None:
    """The value of a table cell: NaN for a blank one, None for text."""
    text = re.sub(r"−|\\(?:text)?minus(?![A-Za-z])", "-", text)
    text = _MARKUP.sub("", _MARK.sub("", text))
    if text in _BLANK:
        return np.nan
    found = _VALUE.fullmatch(text)
    return float(found.group(1)) if found else None


def _multicolumns(row: str) -> str:
    """`row` with each `\\multicolumn{n}{…}{content}` as its content and n − 1
    empty cells."""
    while (found := _MULTICOLUMN.search(row)) is not None:
        depth, end = 1, found.end()
        while depth and end < len(row):
            depth += {"{": 1, "}": -1}.get(row[end], 0)
            end += 1
        if depth:
            raise ValueError(f"an unclosed \\multicolumn: {row!r}")
        content = row[found.end() : end - 1]
        row = (
            row[: found.start()] + content + "&" * (int(found.group(1)) - 1) + row[end:]
        )
    if r"\multicolumn" in row:
        raise ValueError(f"a \\multicolumn that cannot be read: {row!r}")
    return row


def read_table(path: Path, table: Table) -> np.ndarray:
    """The rings (radius in arcsec, position angle, inclination; n × 3, by
    radius) of the LaTeX table whose caption holds `table.caption`, in the
    arXiv source `path` (a tar.gz).

    A ring takes the cells of a row block by block (`table.block`). A ring
    whose three cells are values is read; one with a blank among them is left
    out, as is a row of text (headings, units, column numbers). A value is a
    number with its error and footnote marks. A ring that mixes values and
    text, a value in no whole block, a radius twice and a table with no ring
    raise ValueError."""
    texts = []
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            source = (
                archive.extractfile(member) if member.name.endswith(".tex") else None
            )
            if source is not None:
                texts.append(source.read().decode("latin-1"))
    bodies = [
        match.group(2)
        for text in texts
        for match in _ENVIRONMENT.finditer(_COMMENT.sub("", text))
        if table.caption in match.group(2)
    ]
    if len(bodies) != 1:
        raise ValueError(f"{path}: {len(bodies)} tables hold {table.caption!r}")
    parts = _DATA.split(bodies[0])
    if len(parts) != 2:
        raise ValueError(f"{path}: {len(parts) - 1} data blocks in {table.caption!r}")
    body = _RULE.sub("", _DATA_END.split(parts[1])[0])
    rings = []
    for row in _ROW_END.split(body):
        cells = [_cell(cell) for cell in re.split(r"(?<!\\)&", _multicolumns(row))]
        known = [v is not None and bool(np.isfinite(v)) for v in cells]
        whole = len(cells) - len(cells) % table.block
        if any(known[whole:]):
            raise ValueError(f"{path}: a value past the last ring in {row!r}")
        for start in range(0, whole, table.block):
            at = [
                start + k
                for k in (table.radius, table.position_angle, table.inclination)
            ]
            if all(known[k] for k in at):
                rings.append([cells[k] for k in at])
            elif any(known[k] for k in at) and any(cells[k] is None for k in at):
                raise ValueError(f"{path}: a ring of values and text in {row!r}")
    found = np.array(rings, float).reshape(-1, 3)
    found[:, 0] *= table.arcsec
    found = found[np.argsort(found[:, 0], kind="stable")]
    if not len(found) or (np.diff(found[:, 0]) == 0).any():
        raise ValueError(f"{path}: {len(found)} rings, or a radius twice")
    return found


def _continuous(angles: np.ndarray) -> np.ndarray:
    """Position angles unwrapped modulo 180°."""
    return np.degrees(np.unwrap(np.radians(2 * angles))) / 2


def warp(pgc: int, root: Path = ROOT) -> Rings | None:
    """The rings of the galaxy of PGC number `pgc`, None where no table fits it."""
    table = next((t for t in TABLES if t.pgc == pgc), None)
    if table is None:
        return None
    catalogue, name = archive(table.key)
    rings = read_table(root / table.key / name, table)
    return Rings(
        tuple(rings[:, 0]),
        tuple(_continuous(rings[:, 1])),
        tuple(rings[:, 2]),
        (table.credit, LICENSE, catalogue.terms_url),
        catalogue.distribution,
    )


def archive(key: str) -> tuple[Catalogue, str]:
    """The manifest entry of a ring table, and the file name of its arXiv source."""
    (catalogue,) = (c for c in load_catalogues("galaxy-structure") if c.key == key)
    (remote,) = catalogue.urls
    return catalogue, remote.name
