"""The value catalogues of planetary nebulae, and their central stars.

Each row names its nebula by its PN G designation, then its usual name.

- Frew, Parker & Bojičić 2016, Table A4 (`frew-2016`, the LaTeX source of the
  e-print): the log10 H-alpha surface brightness corrected for extinction, with
  the axes and the E(B-V) it was computed from, and the statistical distance of
  the surface brightness-radius relation. Their eq. 2 writes S0 = F / 4π θ², θ
  the geometric radius of the axes; the tabulated S0 behaves as F / π θ², our
  check in `export/extrasolar/nebulae.py`, so a flux from it is ours, not the
  paper's. The axes stay with the brightness and are not the nebula's size:
  the paper takes most of them from Tylenda et al. 2003, Ruffle et al. 2004 and
  others (§4.1.1) and measures only some anew, and a row does not say which.
  The paper prefers the distance of the optically thin or thick sub-trend where
  it gives one (§5), else the mean trend's. It is a statistical distance, so it
  is marked low accuracy.
- Deng et al. 2026, table 3 (`deng-2026`): extinction distances in pc, marked
  low accuracy. `Q` grades how other indicators confirm the distance (§5.1):
  3 a central-star distance and one more indicator, 1 one indicator only. It
  grades the check, not the error, so every row is read.
- Tylenda et al. 2003, table 2 (`tylenda-2003`): diameters that the paper
  measures on H-alpha images. A stellar image (`n_Diam` s) is no size.
- Acker et al. 1992 (`acker-1992`): optical diameters in arcsec and log10
  H-beta fluxes in erg cm⁻² s⁻¹ (VizieR's mW/m²) with their mean error,
  compiled from the works that `refs.dat` lists. A limit is no value, nor is
  an error of 0. The reference column holds those works (`acker_references`);
  a private communication of the catalogue's own authors is its own value.
- González-Santamaría et al. 2021, table A1 (`gonzalez-santamaria-2021`): the
  Gaia EDR3 source that is the central star. They pick it by its dereddened
  colour and its offset from the centre, and grade it A, B or C (§2.1); the
  table holds A and B, the groups they publish as their catalogue. C, which
  they call not reliable enough, is a separate table, not read.
- Chornay & Walton 2021 (`chornay-walton-2021`): the same, picked without
  dereddening (González-Santamaría §2.1), so it ranks second: it gives the
  nebulae that González-Santamaría lack, and those whose star of theirs the
  nebula disproves. The ReadMe advises a reliability above 0.8.
  Neither paper's distances are read: the star's own row gives it.
"""

import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows, values
from space_map_data.extrasolar.nebulae.match import EVOLVED, PLANETARY, NebulaMatcher
from space_map_data.extrasolar.nebulae.rows import field_of
from space_map_data.extrasolar.nebulae.values import Given, NebulaValues
from space_map_data.extrasolar.tables import (
    ACKER_1992,
    DENG_2026,
    FREW_2016,
    TYLENDA_2003,
)

FREW_PATH = rows.DIRECTORY / "frew-2016" / "arxiv-1504.01534.tar.gz"
FREW_MEMBER = "SB-radius_paper_arXiv_v3.tex"
DENG_PATH = rows.DIRECTORY / "deng-2026" / "table3.dat"
TYLENDA_PATH = rows.DIRECTORY / "tylenda-2003" / "table2.tsv"
ACKER_DIAMETERS = rows.DIRECTORY / "acker-1992" / "diam.dat.gz"
ACKER_FLUXES = rows.DIRECTORY / "acker-1992" / "hbeta.dat.gz"
ACKER_REFERENCES = rows.DIRECTORY / "acker-1992" / "refs.dat.gz"
CHORNAY_WALTON_PATH = rows.DIRECTORY / "chornay-walton-2021" / "tablea1.dat"
GONZALEZ_SANTAMARIA_PATH = rows.DIRECTORY / "gonzalez-santamaria-2021" / "tablea1.tsv"
# Tylenda et al. 2003, A&A 405, 627: their own measurements.
TYLENDA_BIBCODE = "2003A&A...405..627T"
# The authors of Acker et al. 1992 (its ReadMe).
ACKER_AUTHORS = frozenset(
    {"ACKER", "OCHSENBEIN", "STENHOLM", "TYLENDA", "MARCOUT", "SCHOHN"}
)
# The bibliographic stems of the journals that `refs.dat` spells out.
JOURNALS = tuple(
    (re.compile(rf"^(?:{spelled})\s+(\d+)\s*,\s*([LP]?)(\d+)"), stem)
    for spelled, stem in (
        (r"Astrophys\. J\.,? Suppl\.(?: Ser\.)?", "ApJS"),
        (r"Astrophys\. J\.", "ApJ"),
        (r"Astron\. Astrophys\.,? Suppl\.(?: Ser\.)?", "A&AS"),
        (r"Astron\. Astrophys\.", "A&A"),
        (r"Astron\. J\.", "AJ"),
        (r"Mon\. Not\. R\. Astron\. Soc\.", "MNRAS"),
        (r"Publ?\. Astron\. Soc\. Pac\.", "PASP"),
        (r"Bull\. Astron\. Inst\. Czech\.", "BAICz"),
        (r"Rev\. Mex\. Astron\.(?: Astro(?:fis|phys)\.)?", "RMxAA"),
        (r"Observatory|Obs\.", "Obs"),
        (r"Astrophys\. Space Sci\.", "Ap&SS"),
        (r"Sov\. Astron\.", "SvA"),
        (r"IAU Symposium", "IAUS"),
        (r"Bol\. Obs\. Tonantz\. Tacub\.", "BOTT"),
        (r"Mitteil\. Astron\. Gesellschaft,?", "MitAG"),
    )
)
# refs.dat drops the "de" of de Freitas Pacheco.
ACKER_BIBCODES = {"87.13603": "1987RMxAA..15...89D"}
MIN_RELIABILITY = 0.8
RELIABLE_GROUPS = ("A", "B")
# The distances and central stars stay with the planetary nebulae, which their
# methods are for.
CLASSES = (PLANETARY,)
# A size or a flux measures the nebula, whatever HASH calls it: Tylenda and
# Acker list M 2-9 and Hen 2-104, which HASH calls symbiotic.
MEASURED = tuple(sorted(EVOLVED))
GAIA_DR3 = ("gaia", "dr3")
_VALUE = re.compile(r"^\$?\s*([-+]?\d*\.?\d+)(?:\s*\\pm\s*(\d*\.?\d+))?\s*\$?$")


def names(png: str, name: str) -> list[str]:
    """The names of a row: its PN G designation, then its usual name."""
    return [n for n in (f"PN G{png}" if png else "", name) if n]


def _value(cell: str) -> tuple[float, float]:
    """A LaTeX cell `$x \\pm e$` as (x, e), NaN where absent."""
    found = _VALUE.match(cell.strip())
    if not found:
        return np.nan, np.nan
    error = float(found[2]) if found[2] else np.nan
    return float(found[1]), error


def frew_rows(text: str) -> list[list[str]]:
    """The cells of each row of Table A4 in the LaTeX source."""
    start = text.index("Table A4:")
    end = text.index("\\end{longtable}", start)
    found = []
    for line in text[start:end].splitlines():
        line = line.strip()
        if re.match(r"^\d{3}\.\d\$[-+]\$\d{2}\.\d[a-z]?\s*&", line):
            found.append([c.strip() for c in line.rstrip("\\").split("&")])
    return found


FREW_2016_SOURCE = values.source(FREW_2016, "frew-2016", "a4")


@dataclass
class Frew2016(NebulaValues):
    source: Source = FREW_2016_SOURCE
    classes: tuple[str, ...] = CLASSES
    path: Path = FREW_PATH

    def read(self) -> Given:
        with tarfile.open(self.path) as archive:
            member = archive.extractfile(FREW_MEMBER)
            if member is None:
                raise ValueError(f"{self.path}: no {FREW_MEMBER}")
            text = member.read().decode("utf-8", "replace")
        cells = frew_rows(text)
        pngs = [c[0].replace("$", "") for c in cells]
        axes = np.array([[_value(c[i])[0] for i in (2, 3)] for c in cells])
        surface = np.array([_value(c[6]) for c in cells])
        mean, thin, thick = (
            np.array([_value(c[i]) for c in cells]) for i in (8, 9, 10)
        )
        # kpc. The sub-trend's distance where given, else the mean trend's.
        sub = np.where(np.isfinite(thin[:, :1]), thin, thick)
        found = np.where(np.isfinite(sub[:, :1]), sub, mean) * rows.PC_PER_KPC
        has = np.isfinite(found[:, 0])
        return Given(
            pngs,
            [names(p, c[1].replace("~", " ")) for p, c in zip(pngs, cells)],
            {
                "log_halpha_surface_brightness": surface[:, 0],
                "log_halpha_surface_brightness_error": surface[:, 1],
                "halpha_surface_major_axis": axes[:, 0],
                "halpha_surface_minor_axis": axes[:, 1],
                "halpha_surface_ebv": np.array([_value(c[4])[0] for c in cells]),
                "distance": found[:, 0],
                "distance_error": found[:, 1],
                "distance_method": ["statistical" if h else None for h in has],
                "distance_low_accuracy": [True if h else None for h in has],
            },
        )


DENG_2026_SOURCE = values.source(DENG_2026, "deng-2026", "table3")


@dataclass
class Deng2026(NebulaValues):
    source: Source = DENG_2026_SOURCE
    classes: tuple[str, ...] = CLASSES
    path: Path = DENG_PATH

    def read(self) -> Given:
        lines = rows.read_lines(self.path)
        pngs = [field_of(line, 1, 11) for line in lines]
        n = len(lines)
        return Given(
            pngs,
            [names(p, field_of(line, 13, 37)) for p, line in zip(pngs, lines)],
            {
                "distance": rows.numbers(lines, 39, 42),
                "distance_error": rows.numbers(lines, 44, 47),
                "distance_method": ["dust"] * n,
                "distance_low_accuracy": [True] * n,
            },
        )


TYLENDA_2003_SOURCE = values.source(TYLENDA_2003, "tylenda-2003", "table2")


@dataclass
class Tylenda2003(NebulaValues):
    source: Source = TYLENDA_2003_SOURCE
    classes: tuple[str, ...] = MEASURED
    path: Path = TYLENDA_PATH

    def read(self) -> Given:
        found = []
        with self.path.open(encoding="utf-8") as handle:
            lines = [
                line.rstrip("\n")
                for line in handle
                if line.strip() and not line.startswith("#")
            ]
        header = [h.strip() for h in lines[0].split("\t")]
        for line in lines[3:]:
            row = dict(zip(header, (c.strip() for c in line.split("\t"))))
            if row["n_Diam"] == "s" or not row["Diam"]:
                continue
            found.append(row)
        major = np.array([float(r["Diam"]) for r in found])
        minor = np.array([float(r["Diamb"]) if r["Diamb"] else np.nan for r in found])
        return Given(
            [r["PNG"] for r in found],
            [names(r["PNG"], r["Name"]) for r in found],
            {
                "major_axis": major,
                "minor_axis": np.where(np.isfinite(minor), minor, major),
                "axes_reference": [TYLENDA_BIBCODE] * len(found),
            },
        )


def _bibcode(code: str, text: str) -> str | None:
    """The bibcode of a reference of `refs.dat` in a journal, else None."""
    if code in ACKER_BIBCODES:
        return ACKER_BIBCODES[code]
    given = re.search(r"<\s*([^>]*)>", text)
    if not given:
        return None
    for pattern, stem in JOURNALS:
        found = pattern.match(given[1])
        if found:
            break
    else:
        return None
    volume, qualifier, page = found[1], found[2] or ".", found[3]
    # A code starts with the year (`91..1504`) or ends with it (`CD61`).
    year = code[:2] if code[:2].isdigit() else code[-2:]
    initial = re.sub(r"[^A-Za-z]", "", text)[:1].upper()
    return f"19{year}{stem:.<5}{volume:.>4}{qualifier}{page:.>4}{initial}"


def acker_references(path: Path = ACKER_REFERENCES) -> dict[str, str | None]:
    """Each code of `refs.dat`, without its spaces, as the work it names: a
    bibcode where it is a journal's, else its authors and source as written.
    None for a private communication of the catalogue's own authors."""
    texts: dict[str, list[str]] = {}
    for line in rows.read_lines(path):
        texts.setdefault(line[:8].replace(" ", ""), []).append(line[8:].strip())
    found: dict[str, str | None] = {}
    for code, lines in texts.items():
        text = re.sub(r"\s+", " ", " ".join(lines)).removeprefix("== ")
        authors, _, rest = text.partition("<")
        source = rest.partition(">")[0].strip()
        surnames = {a.strip().rsplit(" ", 1)[0].upper() for a in authors.split(",")}
        own = "private communication" in source.lower() and surnames <= ACKER_AUTHORS
        written = f"{authors.strip().rstrip(',')}, {source}"
        found[code] = None if own else _bibcode(code, text) or written
    return found


def cited(cells: list[str], references: dict[str, str | None]) -> list[str | None]:
    """The works of each reference cell (`88..3092, 71..9065`), joined by `;`;
    None where all are the catalogue's own, "" where none is known."""
    found = []
    for cell in cells:
        codes = [c.replace(" ", "") for c in cell.split(",") if c.strip()]
        known = [c for c in codes if c in references]
        works = [w for c in known if (w := references[c])]
        found.append(";".join(dict.fromkeys(works)) if works or not known else None)
    return found


ACKER_1992_SOURCE = values.source(ACKER_1992, "acker-1992", "v84")


@dataclass
class Acker1992(NebulaValues):
    """A value whose references are all unknown to `refs.dat` is left out."""

    source: Source = ACKER_1992_SOURCE
    classes: tuple[str, ...] = MEASURED
    diameters: Path = ACKER_DIAMETERS
    fluxes: Path = ACKER_FLUXES
    references: Path = ACKER_REFERENCES

    def read(self) -> Given:
        known = acker_references(self.references)
        lines = [
            line
            for line in rows.read_lines(self.diameters)
            if not field_of(line, 13, 13) and rows.number(field_of(line, 14, 19)) > 0
        ]
        size = dict(
            zip(
                (field_of(line, 1, 10) for line in lines),
                zip(
                    (rows.number(field_of(line, 14, 19)) for line in lines),
                    cited([field_of(line, 22, 49) for line in lines], known),
                ),
            )
        )
        lines = [
            line
            for line in rows.read_lines(self.fluxes)
            if np.isfinite(rows.number(field_of(line, 13, 18)))
        ]
        flux = {
            field_of(line, 1, 10): (
                rows.number(field_of(line, 13, 18)),
                rows.number(field_of(line, 21, 24)),
                reference,
            )
            for line, reference in zip(
                lines, cited([field_of(line, 28, 64) for line in lines], known)
            )
        }
        size = {p: v for p, v in size.items() if v[1] != ""}
        flux = {p: v for p, v in flux.items() if v[2] != ""}
        pngs = sorted(size.keys() | flux.keys())
        diameter = np.array([size.get(p, (np.nan,))[0] for p in pngs])
        log = np.array([flux.get(p, (np.nan,))[0] for p in pngs])
        error = np.array([flux.get(p, (np.nan, np.nan))[1] for p in pngs])
        return Given(
            pngs,
            [names(p, "") for p in pngs],
            {
                "major_axis": diameter,
                "minor_axis": diameter,
                "axes_reference": [size.get(p, (0, None))[1] for p in pngs],
                "log_hbeta_flux": log,
                "log_hbeta_flux_error": np.where(error > 0, error, np.nan),
                "hbeta_reference": [flux.get(p, (0, 0, None))[2] for p in pngs],
            },
        )


def central_stars(
    matcher: NebulaMatcher,
    gonzalez_santamaria: Path = GONZALEZ_SANTAMARIA_PATH,
    chornay_walton: Path = CHORNAY_WALTON_PATH,
) -> pa.Table:
    """PARENTS rows from the first id of each planetary nebula to the Gaia
    DR3 id of its central star, in rank order: González-Santamaría et al.'s
    rows, then Chornay & Walton's. The commit takes a nebula's first star
    that its nebula does not disprove (`distances.disproved`); a star that
    the registry lacks ends the search, so it gives no link rather than the
    next source's other star."""
    table = read_asu_tsv(
        gonzalez_santamaria,
        {"PNG": "png", "OName": "name", "GaiaEDR3": "gaia", "Group": "group"},
    )
    table = table.filter(pc.is_in(table["group"], pa.array(RELIABLE_GROUPS)))
    ranked = [
        [
            ([png, name or ""], gaia)
            for png, name, gaia in zip(
                *(table[c].to_pylist() for c in ("png", "name", "gaia")), strict=True
            )
        ],
        [
            (
                names(field_of(line, 1, 11), field_of(line, 13, 43)),
                field_of(line, 45, 63),
            )
            for line in rows.read_lines(chornay_walton)
            if rows.number(field_of(line, 110, 128)) > MIN_RELIABILITY
            and field_of(line, 45, 63)
        ],
    ]
    return pa.concat_tables(
        values.links_of(
            matcher.reach([n for n, _ in found], CLASSES).claims,
            GAIA_DR3,
            [g for _, g in found],
        )
        for found in ranked
    )
