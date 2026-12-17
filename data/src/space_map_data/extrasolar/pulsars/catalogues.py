"""The pulsar catalogues besides ATNF, as the ingest reads them.

- McGill Online Magnetar Catalog (Olausen & Kaspi 2014), TabO1.csv. A name
  marked "#" is a candidate and "##" a rotation-powered pulsar with a
  magnetar's outbursts; neither is a magnetar of the catalogue. A value
  marked "<", ">" or "~" in its `_lim` column is a limit or a guess: a limit
  is no value, a guess has no error. `kT` is the blackbody temperature of the
  persistent X-rays, with `Ref_Xray`, McGill's code of its paper.
- The new pulsars of the FAST GPPS survey (Han et al. 2021), from its web
  page: the survey's number, the J name, a beam position with no error, P
  and DM. The number is the key: the page gives a few names to two pulsars.
  A P of nines only (99.9999, 9.99999) stands for none. Their YMW16 distances
  (Yao, Manchester & Wang 2017) come from `scripts/gpps_ymw16_distances.py`,
  which runs pygedm in its own venv (YMW16_COMMAND) after each download of
  the page.
- Published pulsar parallaxes (Chatterjee, Cornell), Parallaxes.txt. A
  value that the list copies wrong from its paper takes the paper's value
  (LIST_ERRATA).
- Globular clusters (Baumgardt), combined_table.txt: the distance and the
  tidal radius of each cluster.
- Pulsars in globular clusters (Freire), GCpsr.txt: the J names.
- The third Fermi LAT pulsar catalogue (Smith et al. 2023): the J names.
- Masses of neutron stars (Freire), NS_masses.txt: the main table of the
  page, one system per row. The columns are the name, the spin frequency
  (Hz), Pb (d), x
  (lt-s), the mass function, the total mass, the pulsar's mass, the
  companion's mass (M☉) and the kind of system. A row that starts with "e"
  is another measurement of the row above, and an indented row is the outer
  orbit of a triple: both are left out. An error in brackets counts in the
  last digits of its value: "1.49(+23/-20)" is 1.49 +0.23 -0.20, at 1σ.
- Thermal luminosities of cooling neutron stars (Potekhin et al. 2020, the
  table kept up to date at the Ioffe Institute), cooldat.html: one row per
  star in a <PRE> block, in sections (CCO-like, ordinary pulsars, high-B
  pulsars, XINSs, upper limits, small hot spots). Each value is min, mid,
  max, with "---" for none: min and max are the 1σ bounds or limits. T∞ is
  the redshifted effective temperature in eV. Where two components of a fit
  give the luminosity, min is the coldest and max the hottest, with no mid.
  The anchors labelled S link the spectral papers on ADS.
"""

import csv
import html
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from astropy.io import fits

from space_map_data.extrasolar.pulsars.atnf import sexagesimal
from space_map_data.utils.paths import DERIVED_DIR, SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

REMNANTS_DIR = SOURCES_CATALOGUES_DIR / "stellar-remnants"
MCGILL_FILE = REMNANTS_DIR / "mcgill-magnetars" / "TabO1.csv"
GPPS_FILE = REMNANTS_DIR / "fast-gpps" / "GPPSnewPSR.html"
PARALLAX_FILE = REMNANTS_DIR / "cornell-pulsar-parallaxes" / "Parallaxes.txt"
FREIRE_FILE = REMNANTS_DIR / "freire-gc-pulsars" / "GCpsr.txt"
FERMI_FILE = REMNANTS_DIR / "fermi-3pc" / "3PC_Catalog+SEDs_20230803.fits"
MASSES_FILE = REMNANTS_DIR / "freire-ns-masses" / "NS_masses.txt"
COOLING_FILE = REMNANTS_DIR / "ioffe-cooling-neutron-stars" / "cooldat.html"
# Not beside the GPPS page: a catalogue download deletes the files that its
# manifest does not name.
GPPS_YMW16_FILE = DERIVED_DIR / "extrasolar" / "fast-gpps" / "ymw16-distances.csv"
GPPS_YMW16_COLUMNS = ("number", "name", "dm", "distance_kpc", "pygedm")
YMW16_COMMAND = (
    "toolbox run -c fedora-toolbox-42"
    " uv run --script data/scripts/gpps_ymw16_distances.py"
)
BAUMGARDT_FILE = (
    SOURCES_CATALOGUES_DIR
    / "star-clusters"
    / "baumgardt-globular-clusters"
    / "combined_table.txt"
)

_MCGILL_MARK = "#"
# The band letter of pulsed radio emission in McGill's `Bands`.
_RADIO = "R"
_LIMIT_MARKS = frozenset("<>")
_GUESS = "~"
# McGill's association of a magnetar in the Magellanic Clouds.
_CLOUDS = re.compile(r"\b(LMC|SMC)\b")
_GPPS_ROW = re.compile(
    r"<!--Name-->(?P<name>[^<]*)</td>"
    r"\s*<td[^>]*><!--gppsNo-->(?:<a[^>]*>)?(?P<number>[^<]*)"
    r".*?<!--Period-->(?P<period>[^<]*)</td>"
    r"\s*<td[^>]*><!--DM-->(?P<dm>[^<]*)</td>"
    r"\s*<td[^>]*><!--RA-->(?P<ra>[^<]*)</td>"
    r"\s*<td[^>]*><!--DEC-->(?P<dec>[^<]*)</td>",
    re.DOTALL,
)
# The characters of a GPPS placeholder period.
_NINES = frozenset("9.")
_FREIRE_NAME = re.compile(r"\s*(?P<name>J\d{4}[+-]\d{2,4}[A-Za-z]*)\s")
# Baumgardt's columns: name, RA, Dec, R_Sun, ΔR_Sun and, 19th, the tidal radius.
_RT_COLUMN = 18


def _number(text: str | None) -> float | None:
    text = (text or "").strip()
    try:
        return float(text) if text else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Magnetar:
    """A McGill magnetar. Position ICRS in deg with errors in arcsec, P in s,
    Ṗ, B in G, Ė in erg/s, age in yr, distance in kpc with its 1σ errors
    (none for a guess), the Magellanic Cloud that holds it (`LMC`, `SMC`,
    None), whether it pulses in radio, and the blackbody kT in keV with its
    errors and McGill's code of its paper."""

    name: str
    ra: float
    dec: float
    ra_error: float | None
    dec_error: float | None
    period: float | None
    period_error: float | None
    period_derivative: float | None
    period_derivative_error: float | None
    b_surface: float | None
    edot: float | None
    age: float | None
    distance: float | None
    distance_plus: float | None
    distance_minus: float | None
    distance_reference: str | None
    cloud: str | None
    radio: bool
    kt: float | None = None
    kt_plus: float | None = None
    kt_minus: float | None = None
    kt_reference: str | None = None


def _value(row: dict[str, str], name: str) -> float | None:
    """A McGill value, None for a limit."""
    if row.get(f"{name}_lim", "").strip() in _LIMIT_MARKS:
        return None
    return _number(row.get(name))


def read_magnetars(path: Path = MCGILL_FILE) -> list[Magnetar]:
    """The magnetars of McGill, candidates left out."""
    found = []
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            name = row["Name"].strip()
            if _MCGILL_MARK in name:
                continue
            dec = sexagesimal(row["Decl"].strip().replace(" ", ":"))
            ra_error = _number(row["RA_Err"])
            guess = row["Dist_lim"].strip() == _GUESS
            cloud = _CLOUDS.search(row["Assoc"])
            found.append(
                Magnetar(
                    name=name,
                    ra=15 * sexagesimal(row["RA"].strip().replace(" ", ":")),
                    dec=dec,
                    # Seconds of time, on ra·cos dec.
                    ra_error=None
                    if ra_error is None
                    else ra_error * 15 * math.cos(math.radians(dec)),
                    dec_error=_number(row["Decl_Err"]),
                    period=_value(row, "Period"),
                    period_error=_number(row["Period_Err"]),
                    period_derivative=_value(row, "Pdot"),
                    period_derivative_error=_number(row["Pdot_Err"]),
                    b_surface=_value(row, "B"),
                    edot=_value(row, "Edot"),
                    age=_value(row, "Age"),
                    distance=_value(row, "Dist"),
                    distance_plus=None if guess else _number(row["Dist_EUp"]),
                    distance_minus=None if guess else _number(row["Dist_EDn"]),
                    distance_reference=row["Ref_Dist"].strip() or None,
                    cloud=cloud[1] if cloud else None,
                    radio=_RADIO in row["Bands"],
                    kt=_number(row.get("kT")),
                    kt_plus=_number(row.get("kT_EUp")),
                    kt_minus=_number(row.get("kT_EDn")),
                    kt_reference=(row.get("Ref_Xray") or "").strip() or None,
                )
            )
    logger.info("McGill: %d magnetars", len(found))
    return found


@dataclass(frozen=True)
class GppsPulsar:
    """A pulsar of the GPPS page: its survey number (gpps0867), J name, beam
    position (ICRS, deg), P in s and DM in pc cm⁻³."""

    number: str
    name: str
    ra: float
    dec: float
    period: float | None
    dm: float | None


def _padded(text: str) -> str:
    """A sexagesimal value with its missing fields as 0: "+19:23" is +19:23:0."""
    sign = text[0] if text[0] in "+-" else ""
    parts = text.lstrip("+-").split(":")
    return sign + ":".join(parts + ["0"] * (3 - len(parts)))


def read_gpps(path: Path = GPPS_FILE) -> list[GppsPulsar]:
    """The pulsars of the GPPS page, in its order."""
    text = path.read_text(encoding="utf-8", errors="replace")
    found = []
    placeholders = 0
    for row in _GPPS_ROW.finditer(text):
        name = html.unescape(row["name"]).strip()
        try:
            ra = 15 * sexagesimal(_padded(row["ra"].strip()))
            dec = sexagesimal(_padded(row["dec"].strip()))
        except ValueError, IndexError:
            logger.warning("GPPS: %s has no position: %r", name, row.groups())
            continue
        period = _number(row["period"])
        if period is None:
            logger.warning("GPPS: %s has no period: %r", name, row["period"])
            continue
        if set(row["period"].strip()) <= _NINES:
            placeholders += 1
            period = None
        number = row["number"].strip()
        found.append(GppsPulsar(number, name, ra, dec, period, _number(row["dm"])))
    logger.info(
        "GPPS: %d pulsars, %d with a placeholder period, stored as none",
        len(found),
        placeholders,
    )
    return found


def read_gpps_ymw16(path: Path, pulsars: list[GppsPulsar]) -> dict[str, float]:
    """The YMW16 distance in kpc of each of `pulsars` with a DM, by number.
    Fails when the file misses one or has another DM: it is from another
    page."""
    with path.open(newline="") as fh:
        rows = {row["number"]: row for row in csv.DictReader(fh)}
    stale = [
        p.number
        for p in pulsars
        if p.dm is not None
        and (p.number not in rows or float(rows[p.number]["dm"]) != p.dm)
    ]
    if stale:
        raise ValueError(
            f"{path} is from another GPPS page ({len(stale)} pulsars differ,"
            f" first {stale[:3]}): run {YMW16_COMMAND}"
        )
    return {number: float(row["distance_kpc"]) for number, row in rows.items()}


@dataclass(frozen=True)
class Parallax:
    """A published parallax in mas with its errors, and where it is from."""

    names: tuple[str, ...]
    parallax: float
    plus: float
    minus: float
    reference: str
    method: str

    @property
    def error(self) -> float:
        return max(self.plus, self.minus)


# The paper's 1σ error (mas) of a value of the list, keyed by the pulsar's J
# name, the value's method, and the parallax and error that the list prints.
# J1738+0333: Ding et al. 2023 (MNRAS 519, 4982), Table 6, give 0.589(46).
LIST_ERRATA = {("J1738+0333", "VLBI (VLBA) + Timing", 0.589, 0.46): 0.046}


def read_parallaxes(path: Path = PARALLAX_FILE) -> list[Parallax]:
    """Each parallax of the list, with the names of its pulsar
    (LIST_ERRATA corrected)."""
    found: list[Parallax] = []
    corrected: list[str] = []
    names: tuple[str, ...] = ()
    fields: dict[str, str] = {}

    def flush() -> None:
        values = [_number(fields.get(key)) for key in ("PI", "eplus", "eminus")]
        parallax, plus, minus = values
        if parallax is not None and plus is not None and minus is not None:
            method = fields.get("Method", "")
            plus, minus = abs(plus), abs(minus)
            key = (names[0] if names else "", method, parallax, max(plus, minus))
            if (error := LIST_ERRATA.get(key)) is not None:
                plus = minus = error
                corrected.append(key[0])
            found.append(
                Parallax(
                    names, parallax, plus, minus, fields.get("Refname", ""), method
                )
            )
        fields.clear()

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("#"):
            continue
        if line.startswith("!!psr"):
            flush()
            names = ()
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key in ("JName", "BName"):
            names = (*names, value) if value else names
        elif key == "PI":
            flush()
            fields[key] = value
        else:
            fields[key] = value
    flush()
    logger.info(
        "Parallaxes: %d values, %d errors corrected", len(found), len(corrected)
    )
    return found


@dataclass(frozen=True)
class Cluster:
    """A globular cluster: ICRS centre in deg, distance and its error in kpc,
    tidal radius in pc."""

    name: str
    ra: float
    dec: float
    distance: float
    distance_error: float
    tidal_radius: float


def read_clusters(path: Path = BAUMGARDT_FILE) -> list[Cluster]:
    found = []
    for line in path.read_text(errors="replace").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        words = line.split()
        found.append(
            Cluster(
                words[0],
                float(words[1]),
                float(words[2]),
                float(words[3]),
                float(words[4]),
                float(words[_RT_COLUMN]),
            )
        )
    return found


def read_cluster_pulsars(path: Path = FREIRE_FILE) -> frozenset[str]:
    """The J names of Freire's pulsars in globular clusters."""
    lines = path.read_text(errors="replace").splitlines()
    return frozenset(
        found["name"] for line in lines if (found := _FREIRE_NAME.match(line))
    )


def read_gamma_ray(path: Path = FERMI_FILE) -> frozenset[str]:
    """The J names of the pulsars of the third Fermi LAT pulsar catalogue."""
    with fits.open(path) as hdus:
        return frozenset(str(name).strip() for name in hdus[1].data["PSRJ"])


@dataclass(frozen=True)
class Bounded:
    """A value with its 1σ errors above and below."""

    value: float
    plus: float
    minus: float


# "1.418(44)" or "1.49(+23/-20)"; the minus can be U+2212.
_BRACKETED = re.compile(
    r"(?P<value>\d+(?:\.(?P<decimals>\d*))?)"
    r"\((?:(?P<error>\d+)|\+(?P<plus>\d+)/[-−](?P<minus>\d+))\)"
)
_MASS_COLUMNS = 9
_ALTERNATE = "e"


def bracketed(text: str) -> Bounded | None:
    """A value whose error in brackets counts in its last digits."""
    found = _BRACKETED.fullmatch(text)
    if found is None:
        return None
    decimals = len(found["decimals"] or "")
    error = found["error"]
    plus = round(int(error or found["plus"]) * 10.0**-decimals, decimals)
    minus = round(int(error or found["minus"]) * 10.0**-decimals, decimals)
    return Bounded(float(found["value"]), plus, minus)


@dataclass(frozen=True)
class SystemMasses:
    """A row of Freire's table: the pulsar's name as he writes it, its
    period in s, its mass and its companion's in M☉, and the kind of system
    (PSR-WD, DNS, …)."""

    name: str
    period: float | None
    mass: Bounded
    companion: Bounded | None
    kind: str


def read_masses(path: Path = MASSES_FILE) -> list[SystemMasses]:
    """The first measurement of each system of Freire's table."""
    found = []
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line[0].isspace():
            continue
        words = line.split()
        if words[0] == _ALTERNATE:
            continue
        mass = bracketed(words[6]) if len(words) == _MASS_COLUMNS else None
        if mass is None:
            skipped += 1
            continue
        frequency = _number(words[1])
        period = 1 / frequency if frequency else None
        found.append(
            SystemMasses(words[0], period, mass, bracketed(words[7]), words[8])
        )
    logger.info("Freire masses: %d systems, %d rows unread", len(found), skipped)
    return found


# The sections of the Ioffe table, by the start of their heading.
CCO, ORDINARY, HIGH_B, XINS, UPPER_LIMITS, HOT_SPOTS = (
    "Weakly magnetized",
    "Ordinary pulsars",
    "High-B pulsars",
    "XINSs",
    "Upper limits",
    "Small hot spots",
)
SECTIONS = (CCO, ORDINARY, HIGH_B, XINS, UPPER_LIMITS, HOT_SPOTS)
_PRE = re.compile(r"<PRE>(.*?)</PRE>", re.DOTALL | re.IGNORECASE)
_ANCHOR = re.compile(r'<a\s+href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_ADS = re.compile(r"/abs/([^/?#]+)")
_SPECTRAL = "S"
_NONE = frozenset({"---", "--"})
# Distance, P, Ṗ, B, t_c, t*, L and T∞: 3 + 4 + 3 + 3 + 3 numbers.
_COOLING_NUMBERS = 16


@dataclass(frozen=True)
class Cooling:
    """A row of the Ioffe table: the name, the section, P in s, B in G,
    the characteristic age in yr, T∞ in eV as min, mid and max, and the ADS
    bibcodes of its spectral papers."""

    name: str
    section: str
    period: float | None
    b_surface: float | None
    age: float | None
    t_min: float | None
    t_mid: float | None
    t_max: float | None
    references: tuple[str, ...]


def _cooling_number(text: str) -> float | None:
    if text in _NONE:
        return None
    return float(text)


def _numbers(words: list[str]) -> list[float | None] | None:
    """The last `_COOLING_NUMBERS` numbers of a row, None when the row ends
    otherwise."""
    numeric = [word in _NONE or _number(word) is not None for word in words]
    last = max((i for i, yes in enumerate(numeric) if yes), default=-1)
    first = last - _COOLING_NUMBERS + 1
    if first < 0 or not all(numeric[first : last + 1]):
        return None
    return [_cooling_number(word) for word in words[first : last + 1]]


def read_cooling(path: Path = COOLING_FILE) -> list[Cooling]:
    """The rows of the Ioffe table, in its order."""
    text = path.read_text(encoding="utf-8", errors="replace")
    block = _PRE.search(text)
    if block is None:
        raise ValueError(f"{path}: no <PRE> table")
    found = []
    section = None
    unread = 0
    for line in block[1].splitlines():
        plain = html.unescape(_TAG.sub("", line)).strip()
        heading = next((name for name in SECTIONS if plain.startswith(name)), None)
        if heading is not None:
            section = heading
            continue
        anchors = _ANCHOR.findall(line)
        if not anchors or section is None:
            continue
        name = html.unescape(_TAG.sub("", anchors[0][1])).strip()
        rest = plain.removeprefix(name).split()
        numbers = _numbers(rest)
        if numbers is None:
            unread += 1
            continue
        references = tuple(
            unquote(ads[1])
            for href, label in anchors[1:]
            if _SPECTRAL in label.split() and (ads := _ADS.search(html.unescape(href)))
        )
        _, _, _, period, _, b_surface, age, *_, t_min, t_mid, t_max = numbers
        found.append(
            Cooling(
                name, section, period, b_surface, age, t_min, t_mid, t_max, references
            )
        )
    logger.info("Ioffe cooling: %d rows, %d unread", len(found), unread)
    return found
