"""The bulges and outer discs of the S4G decompositions (Salo et al. 2015) as
a galaxy source.

Salo et al. 2015 (ApJS 219, 4) fit the 3.6 µm images of the 2,352 S4G
galaxies with models of up to four components. Table 7 gives each galaxy's
final model. Its name (`Mod`, such as `_bdbar`) lists the roles of the
components: b bulge, d disc, z edge-on disc, bar, n nucleus. Each component
has a role label (`C`) and a GALFIT function (`Fn`). In 12 models the label
contradicts the name: a disc labelled B in a model with no b. The name
decides, and the reader logs each such model. A model of the galaxy gives:

- `bulge_share`: B/T, the bulge's fraction of the total model flux, 0 in a
  model with no bulge. A bar, a nucleus or a lens is a component of its own,
  so its light is outside B/T.
- `bulge_sersic_index`: the Sérsic n of the bulge. An `expdisk` or
  `edgedisk` bulge is exponential, n = 1.
- `bulge_radius_ratio`: the bulge's half-light radius over the scale length
  h of the disc, the largest of the `expdisk` and `edgedisk` components
  other than the bulge. An exponential bulge's half-light radius is
  EXPONENTIAL_HALF_LIGHT times its own h. Null in a model with no such disc.
- `bulge_fit_quality`: the paper's quality flag (its section 5.1). 5: the
  data and the decomposition are good. 4: as 5, but the galaxy is near
  edge-on (a Z disc) or its components may be degenerate, such as an inner
  and an outer disc; the paper calls the disc scale lengths uncertain. 3:
  the galaxy needs more components than the pipeline fits, so the model is
  uncertain. Quality 1 and 2 have no model.

`derive_galaxy_structure_relations.py` takes the relations by type from the
same values.

Table 1 (`galaxies`) gives the orientation of each galaxy's outer disc, its
outer isophotes at 3.6 µm, which the decompositions hold fixed:

- `disc_position_angle`: their position angle, east of north.
- `disc_axis_ratio`: 1 − their ellipticity, where the paper flags it a
  reliable inclination (`ok`). It is null where the paper calls the
  inclination uncertain (`u`) or the galaxy near edge-on (`z`, where the
  outer isophotes give its thickness rather than its tilt).

A galaxy of table 1 with no model in table 7 has a disc and no bulge.

A row claims the PGC numbers and the SIMBAD oid of the object of its name,
which the catalogue rows of that galaxy carry as links. So it adds its values
to a galaxy that the catalogues placed, and it never makes one. VizieR adds
SIMBAD's position to each name, so that position can not test the name. A
row is dropped, and logged, when HECATE or Cosmicflows-4 puts a PGC number
of its object outside the radius of the outer isophote that Salo et al.
measure (`Rmax`, `places.Places.farthest`). A galaxy that neither catalogue
lists is not checked.

Licence: none stated; a VizieR table (`galaxy-structure` manifest).
"""

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.structure import EXPONENTIAL_HALF_LIGHT
from space_map_data.extrasolar.galaxies.tree import Parents
from space_map_data.extrasolar.tables import REDSHIFT_TABLE, SALO_2015
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxy-structure" / "salo-2015"
SOURCE = Source(
    name=SALO_2015,
    catalogue="salo-2015",
    release="name",
    home=REDSHIFT_TABLE,
    permanent=False,
    labels=True,
)
# The column of table 7 with each GALFIT function's fraction of the total
# model flux.
FRACTION = {
    "sersic": "f1",
    "edgedisk": "f2",
    "expdisk": "f3",
    "ferrer2": "f4",
    "psf": "f5",
}
# The scale length column of each exponential function.
SCALE = {"edgedisk": "hr2", "expdisk": "hr3"}
# The roles in a model name. `f` marks a bar of fixed length. One model has
# a `halo`.
_ROLES = re.compile(r"bar|halo|[bdznf]")
_COLUMNS = [
    "Name",
    "Mod",
    "Q",
    "C",
    "Fn",
    "Re",
    "n",
    *SCALE.values(),
    *FRACTION.values(),
]


@dataclass(frozen=True)
class Fit:
    """The bulge of one galaxy's model. NaN where the model gives none."""

    quality: int
    share: float
    index: float
    ratio: float


def vizier_rows(path: Path, columns: list[str]) -> Iterator[list[str]]:
    """The cells of `columns` of each row of a VizieR TSV, stripped."""
    with path.open() as lines:
        at: list[int] = []
        rows = False
        for line in lines:
            if line.startswith("#") or not line.strip():
                continue
            cells = line.rstrip("\n").split("\t")
            if not at:
                at = [cells.index(c) for c in columns]
            elif rows:
                yield [cells[i].strip() for i in at]
            # The rows follow the line of dashes under the units.
            rows = rows or line.startswith("-")


def _number(text: str) -> float:
    return float(text) if text else np.nan


def fits(path: Path) -> dict[str, Fit]:
    """The model of each galaxy of table 7, by its name in the table."""
    components: dict[str, list[dict[str, str]]] = {}
    for cells in vizier_rows(path, _COLUMNS):
        row = dict(zip(_COLUMNS, cells))
        components.setdefault(row["Name"], []).append(row)
    found: dict[str, Fit] = {}
    relabelled = []
    for name, parts in components.items():
        found[name], contradicts = _fit(name, parts)
        if contradicts:
            relabelled.append(f"{name} {parts[0]['Mod']}")
    if relabelled:
        logger.warning(
            "Salo 2015: in %d models a label B and the model name disagree on"
            " the bulge; the name decides: %s",
            len(relabelled),
            ", ".join(relabelled),
        )
    return found


def _roles(model: str) -> list[str]:
    roles = _ROLES.findall(model.lstrip("_"))
    if "".join(roles) != model.lstrip("_"):
        raise ValueError(f"Salo 2015: unknown model {model}")
    return roles


def _fit(name: str, parts: list[dict[str, str]]) -> tuple[Fit, bool]:
    """The bulge of a model, and whether a `C` label contradicts the model
    name on the bulge."""
    labelled = [p for p in parts if p["C"] == "B"]
    named = "b" in _roles(parts[0]["Mod"])
    if named and len(labelled) != 1:
        raise ValueError(f"Salo 2015 {name}: {len(labelled)} bulges")
    bulge = labelled[0] if named else None
    discs = [
        _number(p[SCALE[p["Fn"]]]) for p in parts if p["Fn"] in SCALE and p is not bulge
    ]
    disc = max(discs, default=np.nan)
    share, index, radius = 0.0, np.nan, np.nan
    if bulge is not None:
        share = _number(bulge[FRACTION[bulge["Fn"]]])
        if bulge["Fn"] == "sersic":
            index, radius = _number(bulge["n"]), _number(bulge["Re"])
        elif bulge["Fn"] in SCALE:
            index = 1.0
            radius = EXPONENTIAL_HALF_LIGHT * _number(bulge[SCALE[bulge["Fn"]]])
    fit = Fit(quality=int(parts[0]["Q"]), share=share, index=index, ratio=radius / disc)
    return fit, named != bool(labelled)


def outer_discs(path: Path) -> dict[str, tuple[float, float]]:
    """The outer-disc axis ratio and position angle (deg) of each galaxy of
    table 1; the axis ratio NaN where the paper does not flag it reliable."""
    return {
        name: (1 - _number(ellipticity) if flag == "ok" else np.nan, _number(angle))
        for name, angle, ellipticity, flag in vizier_rows(
            path, ["Name", "PA", "Ell", "Flag"]
        )
    }


def sky_places(path: Path) -> dict[str, tuple[float, float, float]]:
    """The position (deg) that VizieR adds from SIMBAD to each galaxy, and the
    radius (arcsec) of its outer isophote."""
    return {
        name: (_number(ra), _number(dec), _number(outer))
        for name, ra, dec, outer in vizier_rows(path, ["Name", "_RA", "_DE", "Rmax"])
    }


def edge_on(path: Path) -> list[tuple[float, float, float]]:
    """The position (deg) and outer-isophote radius (arcsec) of each galaxy of
    table 1 that the paper flags near edge-on (`z`), as `sky_places` gives
    them."""
    return [
        (_number(ra), _number(dec), _number(outer))
        for ra, dec, outer, flag in vizier_rows(path, ["_RA", "_DE", "Rmax", "Flag"])
        if flag == "z"
    ]


@dataclass
class Salo:
    """The outer discs of the S4G galaxies, and the bulges of those with a
    model."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)

    def names(self) -> pa.Array:
        cells = vizier_rows(self.directory / "galaxies.tsv", ["Name"])
        return pa.array(list(dict.fromkeys(name for (name,) in cells)), pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        found = fits(self.directory / "table7.tsv")
        discs = outer_discs(self.directory / "galaxies.tsv")
        places = sky_places(self.directory / "galaxies.tsv")
        names = list(discs)
        ra, dec, outer = (np.array([places[n][k] for n in names]) for k in range(3))
        linked = idents.link(
            self.source.name,
            names,
            pa.array([[n] for n in names], pa.list_(pa.string())),
            ra,
            dec,
            np.full(len(names), np.nan),
        )
        lost = [names[at] for at in np.flatnonzero(linked.oid == 0)]
        if lost:
            logger.warning(
                "Salo 2015: %d of %d galaxies link no SIMBAD galaxy, so they add"
                " nothing: %s",
                len(lost),
                len(names),
                ", ".join(lost[:20]),
            )
        apart = self.places.farthest(ra, dec, linked.links)
        far = apart > outer
        if far.any():
            logger.warning(
                "Salo 2015: a catalogue puts %d galaxies outside the outer isophote"
                " of their row, so they add nothing: %s",
                int(far.sum()),
                ", ".join(
                    f"{names[at]} {apart[at]:.0f}″ (outer {outer[at]:.0f}″)"
                    for at in np.flatnonzero(far)
                ),
            )
        linked_rows = linked.oid != 0
        logger.info(
            "Salo 2015: no catalogue gives a PGC place to %d linked galaxies,"
            " so their position is not checked",
            int((linked_rows & np.isnan(apart)).sum()),
        )
        keep = np.flatnonzero(linked_rows & ~far)
        kept = [found.get(names[at]) for at in keep]
        disc = np.array([discs[names[at]] for at in keep]).reshape(-1, 2)
        logger.info(
            "Salo 2015: %d galaxies, %d with a reliable disc inclination; %d"
            " models, of quality 5, 4 and 3: %s",
            keep.size,
            int(np.isfinite(disc[:, 0]).sum()),
            sum(f is not None for f in kept),
            ", ".join(
                str(sum(f is not None and f.quality == q for f in kept))
                for q in (5, 4, 3)
            ),
        )
        missing = Fit(quality=0, share=np.nan, index=np.nan, ratio=np.nan)
        models = [f or missing for f in kept]
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": [names[at] for at in keep],
                    "mint": np.zeros(keep.size, bool),
                    "match_ra": ra[keep],
                    "match_dec": dec[keep],
                    "claims": linked.links.take(pa.array(keep)),
                    "disc_axis_ratio": disc[:, 0],
                    "disc_position_angle": disc[:, 1],
                    "bulge_share": [f.share for f in models],
                    "bulge_sersic_index": [f.index for f in models],
                    "bulge_radius_ratio": [f.ratio for f in models],
                    "bulge_fit_quality": [f.quality or None for f in models],
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []
