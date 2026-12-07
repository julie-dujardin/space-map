"""Galaxy families: their Wikidata topics, their tree and the tables of the
rules that tag a galaxy.

A galaxy is in every family that its Redshift values support. A shape family
comes from its `morphological_type`: a revised Hubble type (HECATE, the galaxy
list) or a dwarf class of the Local Volume Galaxies catalogue (LVG). A kind
family comes from a catalogue flag (`bar`, `ring`, `interacting`, `in_void`),
a class of the nucleus (`activity_class`, and `radio_class` for a radio
galaxy or a blazar) or the Local Volume Database sample (`dwarf_sample`,
`absolute_v_mag`). A revised Hubble type that states a family gives the bar
(`bar_of_type`) where `bar` is null, or where `bar` is an estimate and the
type is not. A satellite is a galaxy whose Metadata parent is a galaxy.
`extrasolar/galaxies/kinds.py` applies the rules.

A row kind has a bit and no page: no Wikidata item names it. The object page
shows it as a row. Every family without a parent is below the Galaxies
category page. There is no root family.

See space-map-cache/galaxies-3d/classification/wikidata.md for the QID
research.
"""

import re

# Active galaxies: Q130640765 is the galaxy class. Q46587, the nucleus, has
# more articles, but its articles are about the nucleus.
GALAXY_FAMILY_PAGES: dict[str, tuple[str, ...]] = {
    "elliptical": ("Q184348",),
    "lenticular": ("Q192078",),
    "barred-lenticular": ("Q211422",),
    "spiral": ("Q2488",),
    "barred-spiral": ("Q2490",),
    "irregular": ("Q190397",),
    "dwarf": ("Q190438",),
    "dwarf-spheroidal": ("Q654754",),
    "dwarf-elliptical": ("Q234077",),
    "dwarf-irregular": ("Q3757442",),
    "blue-compact-dwarf": ("Q222058",),
    "ring": ("Q752374",),
    "interacting": ("Q644507",),
    "satellite": ("Q2495",),
    "void": ("Q93884",),
    "active": ("Q130640765",),
    "seyfert": ("Q213930",),
    "liner": ("Q2557101",),
    "radio": ("Q217012",),
    "blazar": ("Q221221",),
    "bl-lac": ("Q195385",),
}
# The kinds with no Wikidata item. Q7073158, the target of the English title
# "Flat-spectrum radio quasar", is the OVV quasar, a narrower class.
ROW_KINDS: tuple[str, ...] = (
    "ultra-faint-dwarf",
    "transition-dwarf",
    "flat-spectrum-radio-quasar",
)

# Bit n of a family mask is family n. The masks are uint64.
FAMILIES: tuple[str, ...] = (*GALAXY_FAMILY_PAGES, *ROW_KINDS)

# The /g/ page of a family is /g/galaxy-<family>.
FAMILY_SLUG_PREFIX = "galaxy-"

# Each family adds these. The closure is transitive.
PARENTS: dict[str, tuple[str, ...]] = {
    "barred-lenticular": ("lenticular",),
    "barred-spiral": ("spiral",),
    **dict.fromkeys(
        (
            "dwarf-spheroidal",
            "dwarf-elliptical",
            "dwarf-irregular",
            "blue-compact-dwarf",
            "transition-dwarf",
        ),
        ("dwarf",),
    ),
    "ultra-faint-dwarf": ("dwarf-spheroidal",),
    **dict.fromkeys(("seyfert", "liner", "radio", "blazar"), ("active",)),
    **dict.fromkeys(("bl-lac", "flat-spectrum-radio-quasar"), ("blazar",)),
}

# The revised Hubble types of each shape family (de Vaucouleurs 1959): the
# class, the family (SA, SAB, SB), the varieties in parentheses, then the
# stage. The text after the stage does not count: an ellipticity (E2), `pec`
# or an uncertain `:`. HECATE writes the stage alone (`lvg.HUBBLE_TYPES`), so
# its types state no family. The galaxy list writes the full type (SAB(rs)bc).
_FAMILY = r"(?:AB|A|B)?(?:\([^)]*\))?"
_END = r"(?![a-z])"
HUBBLE_TYPES: dict[str, re.Pattern[str]] = {
    "elliptical": re.compile(r"^E\+?" + _END),
    "lenticular": re.compile(r"^S" + _FAMILY + r"0(?:[-+]|/a)?" + _END),
    "spiral": re.compile(r"^S" + _FAMILY + r"(?:a|ab|b|bc|c|cd|d|dm|m)" + _END),
    "irregular": re.compile(r"^I" + _FAMILY + r"(?:m|rr?)?-?" + _END),
}
_FAMILY_LETTERS = re.compile(r"^[SI](AB|A|B)")


def bar_of_type(kind: str) -> bool | None:
    """Whether a revised Hubble type has a bar: true for SB, SAB, IB or IAB,
    false for SA or IA, None for a type with no family."""
    found = _FAMILY_LETTERS.match(kind)
    return None if found is None else found[1] != "A"


# The LVG's dwarf classes (Karachentsev et al. 2013, AJ 145, 101) of
# each family. The LVG writes a dwarf spheroidal "Sph". An elliptical or a
# lenticular class is also of the Hubble family: dE of elliptical, dS0em and
# S0em of lenticular.
DWARF_CLASSES: dict[str, tuple[str, ...]] = {
    "elliptical": ("dE", "dEn", "dEem"),
    "lenticular": ("dS0em", "S0em"),
    "irregular": ("Ir", "Irr", "Im", "Im-", "I"),
    "dwarf-spheroidal": ("Sph", "dSph"),
    "dwarf-elliptical": ("dE", "dEn", "dEem"),
    "dwarf-irregular": ("Ir", "Irr", "I"),
    "blue-compact-dwarf": ("BCD",),
    "transition-dwarf": ("Tr", "Tr-"),
}
# The LVG classes of a dwarf galaxy. S0em, the spiral stages and the HI
# clouds of the class column are not dwarf classes. Im counts: it is the
# Magellanic irregular, a dwarf in the Local Volume.
LVG_DWARF_CLASSES = frozenset(
    {"Sph", "dSph", "dE", "dEn", "dEem", "dS0em", "Ir", "Irr", "Im", "Im-", "I"}
    | {"BCD", "Tr", "Tr-"}
)
# The LVDB tables of its dwarfs (Pace 2025, OJAp 8, 142). Its `misc` table
# holds the large galaxies and is not a dwarf sample. Two rows of `candidate`
# are confirmed galaxies, KK 198 and dw1234p3952, both dwarfs.
LVDB_DWARF_SAMPLES = frozenset(
    {
        "dwarf_mw",
        "dwarf_m31",
        "dwarf_local_field",
        "dwarf_local_field_distant",
        "candidate",
    }
)
# Ultra-faint dwarf: fainter than M_V = −7.7 (Simon 2019, ARA&A 57, 375). The
# LVDB has no flag of its own. The tree puts an ultra-faint dwarf below
# `dwarf-spheroidal`, so a dwarf with an irregular or a transition LVG class
# is not one.
ULTRA_FAINT_MAX_ABS_V = -7.7
NOT_ULTRA_FAINT_CLASSES = frozenset(
    (*DWARF_CLASSES["irregular"], *DWARF_CLASSES["transition-dwarf"])
)

# The families of an `activity_class`, by the class before its type: a
# `seyfert-1.9` is a `seyfert`.
ACTIVITY_FAMILIES: dict[str, tuple[str, ...]] = {
    "seyfert": ("seyfert",),
    "liner": ("liner",),
}
# The families of each `radio_class`. A `blazar` is a blazar of uncertain type.
RADIO_FAMILIES: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("fr-i", "fr-ii", "radio-galaxy"), ("radio",)),
    "bl-lac": ("bl-lac",),
    "fsrq": ("flat-spectrum-radio-quasar",),
    "blazar": ("blazar",),
}

# Galaxy Zoo DESI predicted vote fractions over this make a flag: a bar
# (strong plus weak) and a merger. It is a majority of the votes. Walmsley et
# al. 2023 (MNRAS 526, 4768) give no calibrated threshold.
GZ_VOTE_MIN = 0.5
# Buta et al. 2015 (ApJS 217, 32) give each family an index F: SA 0, SAB with
# the A underlined 0.25, SAB 0.5, SAB with the B underlined 0.75, SB 1. A mean
# F of 0.5 or more is a bar of SAB or stronger.
BUTA_BAR_MIN_F = 0.5
# Nair & Abraham 2010 (ApJS 186, 427, Sect. 7) encode the flags as bit masks.
# Bar (column 50): 2^1 strong, 2^2 intermediate, 2^3 weak, 2^4 ansae,
# 2^5 peanut, 2^6 nuclear, 2^7 unsure. The paper lists ansae and peanut as
# bar types (Sect. 3) but counts them with the unsure bars as "possibly
# barred" (Sect. 5.2, Fig. 15), so they give no answer. A nuclear bar is no
# large-scale bar.
NAIR_ABRAHAM_BAR = 1 << 1 | 1 << 2 | 1 << 3
NAIR_ABRAHAM_BAR_UNSURE = 1 << 4 | 1 << 5 | 1 << 7
# Ring (column 51): 2^1 nuclear, 2^2 inner, 2^3 outer.
NAIR_ABRAHAM_RING = 1 << 1 | 1 << 2 | 1 << 3
# Interaction (column 57): 2^4 shells, 2^5 short, 2^6 medium and 2^7 long
# tail, 2^8 bridge. 2^2 disturbed and 2^3 warp show no interaction alone.
NAIR_ABRAHAM_TIDAL = 1 << 4 | 1 << 5 | 1 << 6 | 1 << 7 | 1 << 8
NAIR_ABRAHAM_DISTURBED = 1 << 2 | 1 << 3
