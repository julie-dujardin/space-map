"""Ingest GCAT launchlog.tsv into the launchlog table, then link to objects.

Runs after the earth-sat chain (satcat → probes → celestrak) so every Object
that can carry a COSPAR already exists. Each launchlog row is matched to an
Object by `piece` == `Object.cospar_id`, else by catalogue number; the match sets
`Object.launchlog_jcat`.

launchlog.tsv names the vehicle only; its version comes from launch.tsv.
"""

import csv
import logging
from pathlib import Path

from sqlalchemy import delete, insert, or_, select, update

from space_map_data.constants.earth_sats.launch_vehicles import launch_vehicle_version
from space_map_data.constants.earth_sats.launchlog import parse_sat_type
from space_map_data.ingest.convert import vague_date_to_iso
from space_map_data.models.object import Launchlog, Object
from space_map_data.utils.db import get_session

logger = logging.getLogger(__name__)

# launchlog.tsv column order (header line is "#Launch_Tag\t...").
COLUMNS = (
    "launch_tag",
    "launch_date",
    "piece",
    "type",
    "name",
    "plname",
    "jcat",
    "sat_owner",
    "sat_state",
    "lv_type",
    "flight_id",
    "platform",
    "launch_site",
    "launch_pad",
    "ascent_site",
    "ascent_pad",
    "agency",
    "lv_state",
    "launch_code",
    "ltcite",
)


def _clean(val: str | None) -> str | None:
    """Strip whitespace; treat empty and the bare "-" sentinel as None."""
    if val is None:
        return None
    val = val.strip()
    if not val or val == "-":
        return None
    return val


def _variants_by_tag(path: Path) -> dict[str, str | None]:
    """Launch tag → GCAT variant of the vehicle that flew it."""
    variants: dict[str, str | None] = {}
    with open(path, newline="") as f:
        # The notes column holds unbalanced quotes.
        reader = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        columns = [name.lstrip("#") for name in next(reader)]
        tag, variant = columns.index("Launch_Tag"), columns.index("Variant")
        for raw in reader:
            if not raw or raw[0].startswith("#"):
                continue
            variants[raw[tag].strip()] = _clean(raw[variant])
    return variants


class LaunchlogIngestor:
    BATCH = 10_000

    def __init__(self, download_dir: Path):
        self.session = get_session()
        self.path = download_dir / "sources" / "position" / "gcat" / "launchlog.tsv"
        self.launches_path = self.path.with_name("launch.tsv")
        self.total_rows = 0
        self.unknown_launches: set[str | None] = set()
        self.unparsed_dates = 0
        self.multi_piece = 0
        # piece (COSPAR) → primary JCAT, used to set Object.launchlog_jcat.
        self.primary_by_piece: dict[str, str] = {}
        self.jcats: set[str] = set()

    def _parse_rows(self) -> list[dict]:
        """Parse launchlog rows and build the piece → primary-JCAT link map.

        A piece is not unique (sub-objects share it); pick the lexicographically
        smallest JCAT as the primary — launch-level fields (vehicle, pad, site,
        flight) are identical across pieces of the same launch anyway.
        """
        rows: list[dict] = []
        variants = _variants_by_tag(self.launches_path)
        with open(self.path, newline="") as f:
            reader = csv.reader(f, delimiter="\t")
            for raw in reader:
                # Skip the two comment lines (header + "# Updated ...").
                if not raw or raw[0].startswith("#"):
                    continue
                if len(raw) != len(COLUMNS):
                    logger.warning("Skipping malformed launchlog row: %r", raw[:3])
                    continue
                fields = {col: _clean(val) for col, val in zip(COLUMNS, raw)}
                jcat = fields["jcat"]
                if jcat is None:
                    continue
                if jcat in self.jcats:
                    logger.warning("Duplicate launchlog JCAT %s — keeping first", jcat)
                    continue
                self.jcats.add(jcat)

                lv_type, tag = fields["lv_type"], fields["launch_tag"]
                if tag not in variants:
                    self.unknown_launches.add(tag)
                elif lv_type is not None:
                    fields["lv_type"] = launch_vehicle_version(lv_type, variants[tag])

                raw_date = fields.pop("launch_date")  # not a column; kept iso + flag
                launch_date_iso = vague_date_to_iso(raw_date)
                if launch_date_iso is None and raw_date is not None:
                    self.unparsed_dates += 1

                piece = fields["piece"]
                if piece is not None:
                    existing = self.primary_by_piece.get(piece)
                    if existing is None:
                        self.primary_by_piece[piece] = jcat
                    else:
                        self.multi_piece += 1
                        if jcat < existing:
                            self.primary_by_piece[piece] = jcat

                raw_type = fields.pop("type")  # decoded into byte-2..9 columns
                row: dict[str, object] = dict(fields)
                row["launch_date_iso"] = launch_date_iso
                row["launch_date_uncertain"] = raw_date is not None and "?" in raw_date
                row.update(parse_sat_type(raw_type))
                rows.append(row)
        return rows

    def _insert(self, rows: list[dict]) -> None:
        for i in range(0, len(rows), self.BATCH):
            self.session.execute(insert(Launchlog), rows[i : i + self.BATCH])
        self.session.commit()

    def _link_objects(self) -> None:
        """Set Object.launchlog_jcat by COSPAR, else by catalogue number.

        GCAT writes the pieces of before 1963 in Greek letters ("1957 ALP 2"),
        so those match on the number only. The COSPAR goes first: objects that
        share a launch's number each have their own piece.
        """
        object_rows = self.session.execute(
            select(Object.id, Object.cospar_id, Object.norad_cat_id).where(
                or_(Object.cospar_id.is_not(None), Object.norad_cat_id.is_not(None))
            )
        ).all()
        updates = []
        by_number = 0
        for oid, cospar, norad in object_rows:
            jcat = self.primary_by_piece.get(cospar)
            if jcat is None and norad is not None and f"S{norad:05d}" in self.jcats:
                jcat = f"S{norad:05d}"
                by_number += 1
            if jcat is not None:
                updates.append({"id": oid, "launchlog_jcat": jcat})
        for i in range(0, len(updates), self.BATCH):
            self.session.execute(update(Object), updates[i : i + self.BATCH])
        self.session.commit()

        logger.info(
            "Linked %d objects to launchlog rows, %d of them by catalogue number "
            "(%d pieces shared by >1 JCAT)",
            len(updates),
            by_number,
            self.multi_piece,
        )

    def _clear(self) -> None:
        self.session.execute(
            update(Object)
            .where(Object.launchlog_jcat.is_not(None))
            .values(launchlog_jcat=None)
        )
        self.session.execute(delete(Launchlog))
        self.session.commit()

    def run(self) -> None:
        for path in (self.path, self.launches_path):
            if not path.exists():
                logger.warning("%s not found, skipping the launch log", path)
                return
        rows = self._parse_rows()
        self._clear()
        self.total_rows = len(rows)
        self._insert(rows)
        self._link_objects()
        logger.info("Ingested %d launchlog rows", self.total_rows)
        if self.unknown_launches:
            logger.warning(
                "%d launches are not in launch.tsv: their vehicles keep the bare name",
                len(self.unknown_launches),
            )
        if self.unparsed_dates:
            logger.warning(
                "%d/%d launch dates could not be parsed to a datetime",
                self.unparsed_dates,
                self.total_rows,
            )


def ingest(download_dir: Path) -> None:
    LaunchlogIngestor(download_dir).run()
