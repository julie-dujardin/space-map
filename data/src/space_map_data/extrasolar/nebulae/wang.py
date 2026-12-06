"""Wang et al. 2025's all-sky catalogue of molecular clouds from 3D dust.

`table2.csv` is VizieR's J/ApJS/280/16/table2, one row per cloud, keyed by
its sequence number; the catalogue names its clouds by number only. VizieR's
columns: the Galactic centre, the distance in kpc, the projected radius in pc,
the angular area in deg², the mass, and the ICRS centre that VizieR computes
from the Galactic one. The distance is where the cloud's extinction rises in
the 3D dust map, with no error. `Flag` is 1 for a cloud on the boundary of the
Local Bubble (§4.1: nearer than the boundary that the dust map fits, plus
70 pc); those are less dense clouds, and kept.

Licence: none stated on the VizieR page; the article is CC BY 4.0, and the
clouds come from a map built on Gaia DR3 (CC BY-NC 3.0 IGO). Cite Wang et
al. 2025, ApJS 280, 16.
"""

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.nebulae import rows
from space_map_data.extrasolar.nebulae.match import MOLECULAR
from space_map_data.extrasolar.nebulae.rows import NebulaCatalogue, Staged
from space_map_data.extrasolar.tables import WANG_2025

PATH = rows.DIRECTORY / "wang-2025" / "table2.csv"
SOURCE = rows.source(WANG_2025, "wang-2025", "table2")
# deg. The Galactic centre is given to 0.01°.
POSITION_ERROR = 0.01


@dataclass
class Wang(NebulaCatalogue):
    """The molecular clouds of Wang et al. 2025."""

    source: Source = SOURCE
    path: Path = PATH

    def stage(self) -> Staged:
        with self.path.open(newline="", encoding="utf-8") as handle:
            found = list(csv.DictReader(handle))
        ids = [r["Seq"] for r in found]

        def column(name: str) -> np.ndarray:
            return np.array([float(r[name]) for r in found])

        area = column("Area")
        return rows.staged(
            self.source,
            ids,
            column("_RA_icrs"),
            column("_DE_icrs"),
            rows.area_radius(area),
            POSITION_ERROR,
            MOLECULAR,
            {
                "area": area,
                "distance": column("Dist") * rows.PC_PER_KPC,
                "distance_method": ["dust"] * len(ids),
                "distance_low_accuracy": [False] * len(ids),
                "local_bubble_wall": [r["Flag"] == "1" for r in found],
            },
            [[f"Wang 2025 {i}"] for i in ids],
        )
