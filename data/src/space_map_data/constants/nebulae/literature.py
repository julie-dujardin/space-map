"""The works that the nebula catalogues cite for their values, by bibcode
(`references.csv`): the authors and the year, the title with the journal, and
a DOI or ADS link. The entries come from SIMBAD's `ref` and `author` tables. A
work that SIMBAD lacks takes the authors, and the title where one is given,
from the reference list of its catalogue. A bibcode with no entry names no
work, so its value credits only its catalogue.
"""

import csv
from pathlib import Path

from space_map_data.constants.stars.literature import Reference

with (Path(__file__).parent / "references.csv").open(newline="") as fh:
    REFERENCES: dict[str, Reference] = {
        row["bibcode"]: Reference(row["short"], row["title"], row["url"])
        for row in csv.DictReader(fh)
    }
