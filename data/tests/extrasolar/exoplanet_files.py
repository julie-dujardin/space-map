"""Synthetic exoplanet downloads: the three catalogues, SIMBAD, Gaia and the
IAU names, written as the providers write them."""

import csv
import gzip
import json
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa

from space_map_data.download.providers.exoplanets import gaia as gaia_provider
from space_map_data.download.providers.exoplanets import wikidata
from space_map_data.extrasolar.exoplanets.ingest import Inputs
from space_map_data.extrasolar.sources.gaia import ap_schema
from space_map_data.utils.files import write_parquet
from tests.extrasolar.test_stars import gaia_source

ARCHIVE_COLUMNS = (
    "objectid",
    "pl_name",
    "pl_letter",
    "hostid",
    "hostname",
    "hd_name",
    "hip_name",
    "tic_id",
    "sy_name",
    "ra",
    "dec",
    "gaia_dr3_id",
    "gaia_dr2_id",
    "st_spectype",
    "pl_controv_flag",
    "discoverymethod",
    "disc_year",
    "disc_facility",
    "cb_flag",
    "tran_flag",
    "pl_bmassprov",
    "pl_tranmid_systemref",
)
EU_COLUMNS = (
    "name",
    "planet_status",
    "star_name",
    "star_alternate_names",
    "alternate_names",
    "ra",
    "dec",
    "star_sp_type",
    "discovered",
    "detection_type",
    "molecules",
    "mass_measurement_type",
    "radius_measurement_type",
)


def write_csv(path: Path, rows: list[dict], columns: tuple[str, ...] = ()) -> Path:
    header = list(columns)
    for row in rows:
        header += [key for key in row if key not in header]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, header, restval="")
        writer.writeheader()
        writer.writerows(rows)
    return path


@dataclass
class Downloads:
    """Rows of each file; `write` puts them under a directory."""

    archive: list[dict] = field(default_factory=list)
    eu: list[dict] = field(default_factory=list)
    # OEC systems as XML text.
    oec: list[str] = field(default_factory=list)
    # (catalogue, table, kind, object, name, variant, oid)
    simbad_names: list[tuple] = field(default_factory=list)
    # oid → (main_id, otype)
    simbad_basic: dict[str, tuple[str, str]] = field(default_factory=dict)
    simbad_ids: dict[str, list[str]] = field(default_factory=dict)
    simbad_links: list[tuple[str, str]] = field(default_factory=list)
    neighbours: list[dict] = field(default_factory=list)
    orbits: list[dict] = field(default_factory=list)
    # Weak DR4 rows (`dr4_star`) with their `dr3_source_id`.
    gaia_sources: list[dict] = field(default_factory=list)
    # DR4 parameter tables (`test_stars.parameters`); the others have no rows.
    parameters: dict[str, pa.Table] = field(default_factory=dict)
    names: list[dict] = field(default_factory=list)
    # Wikidata items as (QID, archive names, exoplanet.eu pages, articles);
    # none is about a star.
    wikidata_items: list[tuple[str, list[str], list[str], int]] = field(
        default_factory=list
    )

    def write(self, root: Path) -> Inputs:
        simbad = root / "simbad"
        write_csv(
            simbad / "names.csv",
            [
                dict(
                    zip(
                        (
                            "catalogue",
                            "table",
                            "kind",
                            "object",
                            "name",
                            "variant",
                            "oid",
                        ),
                        row,
                    )
                )
                for row in self.simbad_names
            ],
            ("catalogue", "table", "kind", "object", "name", "variant", "oid"),
        )
        write_csv(
            simbad / "basic.csv",
            [
                {"main_id": main_id, "otype": otype, "oid": oid}
                for oid, (main_id, otype) in self.simbad_basic.items()
            ],
            ("main_id", "otype", "oid"),
        )
        write_csv(
            simbad / "ids.csv",
            [
                {"oidref": oid, "ids": "|".join(ids)}
                for oid, ids in self.simbad_ids.items()
            ],
            ("oidref", "ids"),
        )
        write_csv(
            simbad / "h_link.csv",
            [{"child": c, "parent": p} for c, p in self.simbad_links],
            ("child", "parent"),
        )
        oec = root / "systems.xml.gz"
        oec.write_bytes(
            gzip.compress(f"<systems>{''.join(self.oec)}</systems>".encode())
        )
        names = root / "names.json"
        names.write_text(json.dumps(self.names))
        items = root / "wikidata_items.tsv.gz"
        lines = ["\t".join(wikidata.COLUMNS)] + [
            f"<http://www.wikidata.org/entity/{qid}>\t"
            + "\t".join(f'"{"|".join(v)}"' if v else "" for v in (archive, eu))
            + f"\t{articles}\t0"
            for qid, archive, eu, articles in self.wikidata_items
        ]
        items.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
        return Inputs(
            archive=write_csv(root / "pscomppars.csv", self.archive, ARCHIVE_COLUMNS),
            eu=write_csv(root / "catalog.csv", self.eu, EU_COLUMNS),
            oec=oec,
            simbad=simbad,
            neighbourhood=write_csv(
                root / "dr2_neighbourhood.csv",
                self.neighbours,
                (
                    "dr2_source_id",
                    "dr3_source_id",
                    "angular_distance",
                    "magnitude_difference",
                ),
            ),
            orbits=write_csv(
                root / "nss_two_body_orbit.csv",
                self.orbits,
                (
                    "source_id",
                    "solution_type",
                    "period",
                    "inclination",
                    "pos_ascending_node",
                    "dr3_source_id",
                ),
            ),
            gaia_source=self._write_gaia(root / "gaia"),
            names=names,
            wikidata=items,
        )

    def _write_gaia(self, directory: Path) -> Path:
        """The weak DR4 rows and the parameter files beside them."""
        sources = gaia_source(self.gaia_sources).append_column(
            "dr3_source_id",
            pa.array([row["dr3_source_id"] for row in self.gaia_sources], pa.int64()),
        )
        path = directory / gaia_provider.SOURCE_FILE
        write_parquet(sources, path)
        for table, name in gaia_provider.AP_FILES.items():
            rows = self.parameters.get(table, ap_schema(table).empty_table())
            write_parquet(rows, directory / name)
        return path


def archive_planet(
    objectid: str, name: str, host: str, hostid: str, ra: float, dec: float, **more
) -> dict:
    """A pscomppars row; `more` holds any other column."""
    return {
        "objectid": objectid,
        "pl_name": name,
        "pl_letter": name.split()[-1],
        "hostid": hostid,
        "hostname": host,
        "sy_name": host,
        "ra": ra,
        "dec": dec,
        "pl_controv_flag": "0",
        "discoverymethod": "Transit",
        "disc_year": "2010",
        "cb_flag": "0",
        "pl_bmassprov": "Mass",
        **more,
    }


def eu_planet(name: str, star: str, ra: float, dec: float, **more) -> dict:
    return {
        "name": name,
        "planet_status": "Confirmed",
        "star_name": star,
        "ra": ra,
        "dec": dec,
        "discovered": "2010",
        "detection_type": "Primary Transit",
        **more,
    }
