"""The supernova remnants after Green's: distances, pulsars and the remnants
of the Magellanic Clouds.

- Ranasinghe & Leahy 2022, table 1 (`ranasinghe-leahy-2022`): a distance per
  remnant in kpc, named by a Galactic name of Green's. A revised distance
  (`Dist`) is theirs, from a rotation curve where it names no method (their
  Note 3); else the literature distance (`Distl1`) is read with the bibcodes
  of its references (refs.dat), and left out where it cites none. A limit
  (`l_Dist`, `l_Distl1`) and a range (`Distl2`) are no distance. Asymmetric
  errors give half their bounds. The method becomes a key of METHODS. Only a
  parallax, a proper motion, the Galactic Centre's distance, or the distance
  of an associated object is not marked low accuracy.
- SNRcat (`snrcat`): the pulsar of a remnant, where `context` says that the
  remnant holds a `PSR` with a J name. A pulsar that is only near
  (`close to`, `near`, `overlaps`) or uncertain (`?`) is no link. The link
  holds the ATNF J name. Green's notes describe point sources but name none.
- Bozzetto et al. 2017, table 1 (LMC) and Maggi et al. 2019, table 1 (SMC),
  the LaTeX sources of their e-prints: the confirmed remnants, with the axes
  in arcsec, position angle, 1 GHz flux density and spectral index that the
  papers measure. These mint, with their Cloud as host. Neither paper says
  which axis the position angle follows, so a row that lists its smaller
  axis first has none.
"""

import csv
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.clusters.rows import LMC, SMC
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows, values
from space_map_data.extrasolar.nebulae.match import REMNANT, CrossId, NebulaMatcher
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.nebulae.values import Given, NebulaValues
from space_map_data.extrasolar.tables import (
    BOZZETTO_2017,
    MAGGI_2019,
    RANASINGHE_LEAHY_2022,
)

RANASINGHE_LEAHY_DIR = rows.DIRECTORY / "ranasinghe-leahy-2022"
SNRCAT_PATH = rows.DIRECTORY / "snrcat" / "snrcat-snr.csv"
BOZZETTO_PATH = rows.DIRECTORY / "bozzetto-2017" / "arxiv-1703.02676.tar.gz"
MAGGI_PATH = rows.DIRECTORY / "maggi-2019" / "arxiv-1908.11234.tar.gz"
CLASSES = (REMNANT,)
ATNF = ("atnf", "psrcat")
# deg. Both papers give positions to 0.1 s and 1″.
MAGELLANIC_POSITION_ERROR = 2.0 / 3600
# `PSR J0821-4300` or `PSR B1951+32 = J1952+3252`, not near, not uncertain.
_PULSAR = re.compile(
    r"(?<!close to )(?<!near )(?<!overlaps )PSR (?:B\S+ = )?(J\d{4}[+-]\d{2,4}[A-Z]?)\b(?!\?)"
)
_GALACTIC = re.compile(r"^G(\d+(?:\.\d+)?)([+-])(\d+(?:\.\d+)?)$")
# Ranasinghe & Leahy's `Method` as a `distance_method` key, a closed set that a
# client names in its own words; a method not listed stays as given.
METHODS = {
    "Parallax measurement": "parallax",
    "Proper motion": "proper-motion",
    "Proper motion + v _shock": "expansion",
    "Proper motion + v _exp": "expansion",
    "GC": "galactic-centre",
    "MC association": "association",
    "Pulsar association": "association",
    "PWN association": "association",
    "Object associations": "association",
    "H II distance": "association",
    "Kinematic distance": "kinematic",
    "CO observations": "kinematic",
    "High-V H I clouds": "kinematic",
    "3 kpc arm": "spiral-arm",
    "Crux-Scutum arm": "spiral-arm",
    "Norma arm": "spiral-arm",
    "Perseus arm": "spiral-arm",
    "Sagittarius-Carina arm": "spiral-arm",
    "Scutum-Crux arm": "spiral-arm",
    "Optical extinction": "dust",
    "Stats+optical color excess": "dust",
    "Absorption column": "absorption",
    "H I column density": "absorption",
    "Sedov estimates": "sedov",
    "PWN": "estimate",
    "Estimation": "estimate",
    "Estimation (z distance)": "estimate",
    "Diameter estimation": "estimate",
    "C IV luminosity estimation": "estimate",
    "^26Al gamma-ray emission": "estimate",
}
# The methods that are not low accuracy.
ACCURATE = frozenset(
    {"parallax", "proper-motion", "expansion", "galactic-centre", "association"}
)


def green_names(name: str) -> list[str]:
    """The names of Green's remnant that a short Galactic name gives:
    G0.3+0.0 is SNR G000.3+00.0. A zero latitude is spelled both ways."""
    found = _GALACTIC.match(name.strip())
    if not found:
        return []
    lon, sign, lat = float(found[1]), found[2], float(found[3])
    signs = ("+", "-") if lat == 0 else (sign,)
    return [f"SNR G{lon:05.1f}{s}{lat:04.1f}" for s in signs]


def method(given: str) -> str | None:
    if not given:
        return None
    return METHODS.get(given, given)


RANASINGHE_LEAHY_2022_SOURCE = values.source(
    RANASINGHE_LEAHY_2022, "ranasinghe-leahy-2022", "table1"
)


@dataclass
class RanasingheLeahy2022(NebulaValues):
    source: Source = RANASINGHE_LEAHY_2022_SOURCE
    classes: tuple[str, ...] = CLASSES
    directory: Path = RANASINGHE_LEAHY_DIR

    def read(self) -> Given:
        bibcodes = {
            line[:3].strip(): line[29:48].strip()
            for line in rows.read_lines(self.directory / "refs.dat")
        }
        ids, given_names = [], []
        found: dict[str, list] = {
            k: []
            for k in (
                "distance",
                "distance_error",
                "distance_method",
                "distance_low_accuracy",
                "distance_reference",
            )
        }
        for line in rows.read_lines(self.directory / "table1.dat"):
            cells = [c.strip() for c in line.split("|")]
            revised = rows.number(cells[16])
            given = method(cells[9])
            if np.isfinite(revised) and not cells[15]:
                d, error, reference = revised, rows.number(cells[17]), None
                given = given or "kinematic"
            elif cells[4] and not cells[3] and not cells[5]:
                d = rows.number(cells[4])
                lower = rows.number(cells[6])
                error = values.half_bounds(lower, rows.number(cells[7] or cells[6]))
                refs = [bibcodes.get(r.strip()) for r in cells[14].split(",") if r]
                reference = ";".join(r for r in refs if r)
                if not reference:
                    continue
            else:
                continue
            ids.append(cells[1])
            given_names.append(green_names(cells[1]))
            found["distance"].append(d * rows.PC_PER_KPC)
            found["distance_error"].append(error * rows.PC_PER_KPC)
            found["distance_method"].append(given)
            found["distance_low_accuracy"].append(given not in ACCURATE)
            found["distance_reference"].append(reference)
        return Given(ids, given_names, found)


def pulsars(matcher: NebulaMatcher, path: Path = SNRCAT_PATH):
    """PARENTS rows from the first id of each remnant to the ATNF J name of
    its pulsar, where SNRcat lists a certain pulsar and names it."""
    # The file is Latin-1: its degree signs are byte 0xBA.
    with path.open(encoding="latin-1") as handle:
        lines = handle.read().splitlines()
    start = next(at for at, line in enumerate(lines) if line.startswith("G;"))
    found = [
        r
        for r in csv.DictReader(lines[start:], delimiter=";")
        if "PSR" in r["remnant"].split(",")
    ]
    reached = matcher.reach([[f"SNR {r['G']}"] for r in found], CLASSES)
    named = [_PULSAR.search(r["context"] or "") for r in found]
    return values.links_of(reached.claims, ATNF, [m[1] if m else None for m in named])


def _latex(text: str) -> str:
    """A LaTeX cell as plain text."""
    text = text.replace("\\,", " ").replace("$", "").replace("--", "-")
    text = re.sub(r"\\textbf\{([^}]*)\}", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _sexagesimal(text: str, hours: bool) -> float:
    parts = [float(p) for p in re.findall(r"[\d.]+", text)]
    value = rows.sexagesimal(*parts[:3])
    value = value * 15 if hours else value
    return -value if text.strip().startswith(("-", "−")) else value


def _pm(cell: str) -> float:
    found = re.match(r"^-?\s*-?[\d.]+", _latex(cell).replace("−", "-"))
    return float(found[0].replace(" ", "")) if found else np.nan


def table_rows(text: str, start: str, end: str) -> list[list[str]]:
    """The cells of the data rows of a LaTeX table between two markers."""
    body = text[text.index(start) :]
    body = body[: body.index(end)]
    found = []
    for line in body.splitlines():
        line = line.split("%")[0].strip()
        if re.match(r"^J?\d{4}-\d{4}\s*&", line):
            found.append([c.strip() for c in line.rstrip("\\").split("&")])
    return found


@dataclass
class MagellanicRemnants(NebulaCatalogue):
    """The confirmed remnants of a Cloud from an e-print's table. The
    columns of the flux density and the spectral index differ by paper."""

    host: CrossId = LMC
    path: Path = BOZZETTO_PATH
    member: str = ""
    start: str = ""
    end: str = ""
    flux_at: int = 0
    index_at: int = 0

    def stage(self) -> Staged:
        with tarfile.open(self.path) as archive:
            handle = archive.extractfile(self.member)
            if handle is None:
                raise ValueError(f"{self.path}: no {self.member}")
            text = handle.read().decode("utf-8", "replace")
        cells = table_rows(text, self.start, self.end)
        ids = [f"MCSNR J{c[0].removeprefix('J')}" for c in cells]
        axes = [re.findall(r"[\d.]+", c[4]) for c in cells]
        major = np.array([float(a[0]) if a else np.nan for a in axes])
        minor = np.array([float(a[1]) if len(a) > 1 else np.nan for a in axes])
        flux = np.array([_pm(c[self.flux_at]) for c in cells])
        names = [
            [i, *([_latex(c[1])] if _latex(c[1]) else [])] for i, c in zip(ids, cells)
        ]
        return rows.staged(
            self.source,
            ids,
            np.array([_sexagesimal(c[2], True) for c in cells]),
            np.array([_sexagesimal(_latex(c[3]), False) for c in cells]),
            np.fmax(major, minor) / 2 / rows.ARCSEC_PER_DEG,
            MAGELLANIC_POSITION_ERROR,
            REMNANT,
            {
                "major_axis": np.fmax(major, minor),
                "minor_axis": np.fmin(major, minor),
                "position_angle": np.where(
                    minor > major, np.nan, [rows.number(c[5]) for c in cells]
                ),
                "status": ["confirmed"] * len(ids),
                "flux_1ghz": flux,
                "flux_1ghz_lower_limit": [None if np.isnan(f) else False for f in flux],
                "spectral_index": np.array([_pm(c[self.index_at]) for c in cells]),
            },
            names,
            [self.host] * len(ids),
        )


def bozzetto(matcher: NebulaMatcher) -> MagellanicRemnants:
    return MagellanicRemnants(
        source=rows.source(BOZZETTO_2017, "bozzetto-2017", "table1"),
        matcher=matcher,
        host=LMC,
        path=BOZZETTO_PATH,
        member="LMC_SNR_Statistics.F1.V4.tex",
        start="label{tab:lmcsnrs}",
        end="\\end{longrotatetable}",
        flux_at=8,
        index_at=7,
    )


def maggi(matcher: NebulaMatcher) -> MagellanicRemnants:
    return MagellanicRemnants(
        source=rows.source(MAGGI_2019, "maggi-2019", "table1"),
        matcher=matcher,
        host=SMC,
        path=MAGGI_PATH,
        member="smcsnrs_arxiv.tex",
        start="\\caption{SNRs in the SMC.}",
        end="\\end{tabular}",
        flux_at=9,
        index_at=10,
    )
