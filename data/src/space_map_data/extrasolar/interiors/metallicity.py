"""The metallicity that a star's panel shows, for the interior fit.

This is the rule of `frontend/src/components/detail/sections/star/metallicity.ts`
over Point source rows: the star's kind from its colour and absolute G, then
the first source in that kind's order with a value that holds. A compact star
(the export's `compact`, `families.compact`) has a kind of its own. No source
holds for it, because the surveys and Gaia's models are for normal stars. A change to
one file needs the same change in the other. Both test suites check the
stars of `data/tests/fixtures/star_metallicity.json`.

Each value comes with a width in dex: the published error, half the published
range, else DEFAULT_SIGMA. The fit reads [M/H] as [Fe/H], because the grid has
[α/Fe] = 0. A calibrated GSP-Spec value is stored only where it passes the
DR4 quality cut (`sources.gaia.gspspec_holds`).
"""

from collections.abc import Callable

import numpy as np
import pyarrow as pa

from space_map_data.utils.arrays import floats

OBA, FGK_DWARF, GIANT, M_DWARF = "oba", "fgkDwarf", "giant", "mDwarf"
COMPACT = "compact"
# No colour or no absolute G.
NO_KIND = ""
# BP − RP of an F0 and an M0 dwarf.
OBA_MAX_COLOUR = 0.4
M_DWARF_MIN_COLOUR = 1.84
# A giant is brighter than this absolute G: 2 mag over a straight main
# sequence, with no extinction.
GIANT_SLOPE = 2.8
GIANT_INTERCEPT = 0.3
# A source that publishes no error.
DEFAULT_SIGMA = 0.1

PASTEL = "pastel-2020"
APOGEE = "apogee-dr17"
XHIP = "xhip"
GSPSPEC = "gaia-dr3-gspspec"
LAMOST = "lamost-dr10"
# GSP-Phot's [M/H], from Gaia DR4 ap_xp: the XP metallicity.
GSPPHOT = "gaia-dr3-gspphot"
# DR4 validates the GSP-Phot [M/H] of hot stars to 0.3 dex only for G < 16.
OBA_GSPPHOT_MAX_G = 16.0

# The Point source columns that `choose` reads, besides the colour and G.
COLUMNS = (
    "feh_pastel",
    "feh_pastel_min",
    "feh_pastel_max",
    "feh_apogee",
    "feh_apogee_error",
    "mh_apogee",
    "mh_apogee_error",
    "feh_xhip",
    "feh_xhip_error",
    "feh_xhip_quality",
    "mh_gspspec",
    "mh_gspspec_lower",
    "mh_gspspec_upper",
    "mh_gspspec_calibrated",
    "feh_gspspec_calibrated",
    "fem_gspspec",
    "fem_gspspec_lower",
    "fem_gspspec_upper",
    "mh_lamost",
    "mh_lamost_error",
    "activity_lamost",
    "mh_gspphot",
    "mh_gspphot_lower",
    "mh_gspphot_upper",
    "phot_g_mean_mag",
    "phot_bp_mean_mag",
    "phot_rp_mean_mag",
)

# A source's value and width for each row, NaN where it has none that holds.
type Values = tuple[np.ndarray, np.ndarray]
type Rule = Callable[[pa.Table], Values]


def star_kind(colour: np.ndarray, abs_g: np.ndarray) -> np.ndarray:
    """The kind of each star, NO_KIND without a colour or an absolute G."""
    kind = np.full(colour.size, NO_KIND, "<U10")
    known = np.isfinite(colour) & np.isfinite(abs_g)
    oba = known & (colour < OBA_MAX_COLOUR)
    giant = known & ~oba & (abs_g < GIANT_SLOPE * colour + GIANT_INTERCEPT)
    dwarf = known & ~oba & ~giant
    kind[oba] = OBA
    kind[giant] = GIANT
    kind[dwarf & (colour < M_DWARF_MIN_COLOUR)] = FGK_DWARF
    kind[dwarf & (colour >= M_DWARF_MIN_COLOUR)] = M_DWARF
    return kind


def _flag(table: pa.Table, name: str, value: bool) -> np.ndarray:
    """True where the column holds `value`; a null holds neither."""
    column = table[name]
    return (column.fill_null(not value).to_numpy(zero_copy_only=False) == value) & (
        column.is_valid().to_numpy(zero_copy_only=False)
    )


def _width(table: pa.Table, low: str, high: str) -> np.ndarray:
    return (floats(table, high) - floats(table, low)) / 2


def _with_error(table: pa.Table, name: str) -> Values:
    return floats(table, name), floats(table, f"{name}_error")


def first(*found: Values) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The first finite value of each row, its width, and the index of its
    source in `found`, -1 where no source has one."""
    value = np.full(found[0][0].size, np.nan)
    width = np.full(value.size, np.nan)
    index = np.full(value.size, -1)
    for k, (its_value, its_width) in enumerate(found):
        take = (index < 0) & np.isfinite(its_value)
        value[take], width[take], index[take] = its_value[take], its_width[take], k
    return value, width, index


def _either(*rules: Rule) -> Rule:
    def rule(table: pa.Table) -> Values:
        return first(*(each(table) for each in rules))[:2]

    return rule


def _pastel(table: pa.Table) -> Values:
    return floats(table, "feh_pastel"), _width(
        table, "feh_pastel_min", "feh_pastel_max"
    )


def _xhip(table: pa.Table) -> Values:
    """Quality C is uncalibrated."""
    quality = table["feh_xhip_quality"].to_numpy(zero_copy_only=False)
    value, sigma = _with_error(table, "feh_xhip")
    return np.where(np.isin(quality, ["A", "B"]), value, np.nan), sigma


def _gspspec_mh(table: pa.Table) -> Values:
    return floats(table, "mh_gspspec_calibrated"), _width(
        table, "mh_gspspec_lower", "mh_gspspec_upper"
    )


def _gspspec_feh(table: pa.Table) -> Values:
    """[Fe/H] with the range of [Fe/M]."""
    return floats(table, "feh_gspspec_calibrated"), _width(
        table, "fem_gspspec_lower", "fem_gspspec_upper"
    )


def _lamost(table: pa.Table) -> Values:
    """Zhang et al. 2025 advise caution for stars with Hα emission."""
    value, sigma = _with_error(table, "mh_lamost")
    return np.where(_flag(table, "activity_lamost", False), value, np.nan), sigma


def _gspphot(table: pa.Table) -> Values:
    return floats(table, "mh_gspphot"), _width(
        table, "mh_gspphot_lower", "mh_gspphot_upper"
    )


def _gspphot_bright(table: pa.Table) -> Values:
    value, width = _gspphot(table)
    bright = floats(table, "phot_g_mean_mag") < OBA_GSPPHOT_MAX_G
    return np.where(bright, value, np.nan), width


_gspspec = _either(_gspspec_feh, _gspspec_mh)
# APOGEE gives [Fe/H] first, but [M/H] first for an M dwarf.
_apogee_feh = _either(
    lambda t: _with_error(t, "feh_apogee"), lambda t: _with_error(t, "mh_apogee")
)
_apogee_mh = _either(
    lambda t: _with_error(t, "mh_apogee"), lambda t: _with_error(t, "feh_apogee")
)

FGK_DWARF_ORDER: tuple[tuple[str, Rule], ...] = (
    (PASTEL, _pastel),
    (APOGEE, _apogee_feh),
    (XHIP, _xhip),
    (GSPSPEC, _gspspec),
    (GSPPHOT, _gspphot),
)
# An O, B or A star takes GSP-Phot only below OBA_GSPPHOT_MAX_G. A star with no
# kind takes the FGK order. A compact star takes none.
ORDER: dict[str, tuple[tuple[str, Rule], ...]] = {
    OBA: ((PASTEL, _pastel), (XHIP, _xhip), (GSPPHOT, _gspphot_bright)),
    FGK_DWARF: FGK_DWARF_ORDER,
    GIANT: (
        (PASTEL, _pastel),
        (APOGEE, _apogee_feh),
        (GSPSPEC, _gspspec),
        (XHIP, _xhip),
        (GSPPHOT, _gspphot),
    ),
    M_DWARF: (
        (APOGEE, _apogee_mh),
        (LAMOST, _lamost),
        (GSPSPEC, _gspspec_mh),
        (GSPPHOT, _gspphot),
    ),
    NO_KIND: FGK_DWARF_ORDER,
    COMPACT: (),
}


def choose(
    table: pa.Table, kind: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The value (dex), width (dex) and source of each row's metallicity; NaN
    and None where no source holds."""
    value = np.full(table.num_rows, np.nan)
    sigma = np.full(table.num_rows, np.nan)
    source = np.full(table.num_rows, None, object)
    table = table.select(list(COLUMNS))
    for name, order in ORDER.items():
        rows = np.flatnonzero(kind == name)
        if not rows.size or not order:
            continue
        part = table.take(pa.array(rows))
        labels = np.array([*(label for label, _ in order), None], object)
        value[rows], sigma[rows], index = first(*(rule(part) for _, rule in order))
        source[rows] = labels[index]
    sigma = np.where(np.isfinite(sigma) & (sigma > 0), sigma, DEFAULT_SIGMA)
    return value, np.where(np.isfinite(value), sigma, np.nan), source
