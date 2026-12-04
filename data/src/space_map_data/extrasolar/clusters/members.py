"""The member stars of the star clusters.

Three catalogues list members by their Gaia DR3 source id. EDR3 and DR3
ids are equal.

- Vasiliev & Baumgardt 2021 (MNRAS 505, 5978; `clusters.zip`): every star
  in the field of 170 globular clusters, with its membership probability.
  The name of a file names its cluster. `ClusterMatcher.named` finds that
  cluster among those that the globular catalogues minted
  (`catalogues`), since an open-cluster catalogue can hold the same name
  as a cluster of its own.
- Hunt & Reffert 2024 (`members.dat.gz`): the members of each cluster, by
  the cluster's name.
- The UCC (`UCC_members.parquet`): the members of each cluster, by its key.

A star is a member at a probability of MIN_PROBABILITY or more. Hunt &
Reffert 2023 drop members under it (Sect. 3.3), and the UCC counts its
members over it (`N_membs`). Vasiliev & Baumgardt give no cut; 0.5 is the
boundary of their mixture model's two classes. The members of a cluster
that the ingest leaves out (Hunt & Reffert type r, UCC `bad_oc`) are
dropped first. A star in two lists, or in two clusters of one list, goes to
the cluster where its probability is higher. A tie goes to the first list
in the order that `parents` gets them.

`Members.integrated_mag` sums the G fluxes of a cluster's members at the
cut, before the dedup. A cluster with no integrated V draws with it.

Licences: Vasiliev & Baumgardt CC BY 4.0, the UCC CC BY 4.0, Hunt & Reffert
none stated. All derive from Gaia (CC BY-NC 3.0 IGO).
"""

import gzip
import io
import logging
import re
import zipfile
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from pyarrow import csv

from space_map_data.download.cds import README, byte_by_byte
from space_map_data.extrasolar.clusters.match import ClusterMatcher, CrossId
from space_map_data.extrasolar.galaxies.tree import PARENTS, Parents
from space_map_data.extrasolar.sources.distances import (
    HUNT_REFFERT_DIR,
    MEMBERS_FILE,
    MIN_MEMBERSHIP,
)
from space_map_data.extrasolar.tables import CROSS_ID
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

MIN_PROBABILITY = MIN_MEMBERSHIP
GAIA_DR3 = ("gaia", "dr3")
VASILIEV_BAUMGARDT_PATH = (
    SOURCES_CATALOGUES_DIR
    / "star-clusters"
    / "vasiliev-baumgardt-2021"
    / "clusters.zip"
)
UCC_MEMBERS_PATH = (
    SOURCES_CATALOGUES_DIR / "star-clusters" / "ucc" / "UCC_members.parquet"
)
# The files of the member catalogues in `clusters.zip`.
_CATALOGUES = "catalogues/"
# The columns of a Vasiliev & Baumgardt file: source_id first, G, the
# membership probability last.
_SOURCE_ID, _G_MAG, _PROBABILITY = "f0", "f12", "f16"
_LETTER, _DIGIT = re.compile(r"[A-Za-z]"), re.compile(r"\d")


class Members(NamedTuple):
    """The members of the clusters of one catalogue."""

    name: str
    # The id of each cluster, the parent end of its members' links.
    clusters: list[CrossId]
    # The index in `clusters` of each member's cluster.
    cluster: np.ndarray
    source_id: np.ndarray
    probability: np.ndarray
    # The G magnitude of each member, NaN for none.
    g_mag: np.ndarray

    def integrated_mag(self) -> np.ndarray:
        """The G magnitude of the summed flux of each cluster's members, NaN
        for a cluster with no member that has a G."""
        flux = np.nan_to_num(10 ** (-0.4 * self.g_mag))
        total = np.bincount(self.cluster, flux, len(self.clusters))
        with np.errstate(divide="ignore"):
            return np.where(total > 0, -2.5 * np.log10(total), np.nan)


def _kept(
    name: str,
    clusters: list[CrossId],
    keys: pa.Array,
    source_id: np.ndarray,
    probability: np.ndarray,
    g_mag: np.ndarray,
) -> Members:
    """The rows of a member list whose cluster key is the id of one of
    `clusters` and whose probability passes the cut."""
    ids = pa.array([cluster[2] for cluster in clusters], pa.string())
    at = pc.index_in(keys, value_set=ids).fill_null(-1).to_numpy()
    listed = at >= 0
    member = listed & (probability >= MIN_PROBABILITY)
    logger.info(
        "%s: %d of %d rows are members; %d rows of clusters left out, %d under"
        " probability %.2f",
        name,
        int(member.sum()),
        at.size,
        int((~listed).sum()),
        int((listed & ~member).sum()),
        MIN_PROBABILITY,
    )
    return Members(
        name,
        clusters,
        at[member].astype(np.int32),
        source_id[member].astype(np.int64),
        probability[member].astype(np.float64),
        g_mag[member].astype(np.float64),
    )


def hunt_reffert(
    release: tuple[str, str], ids: Sequence[str], directory: Path = HUNT_REFFERT_DIR
) -> Members:
    """The members of the clusters `ids` of Hunt & Reffert, keyed by name."""
    readme = (directory / README).read_text(encoding="latin-1")
    fields = {f.label: f for f in byte_by_byte(readme, MEMBERS_FILE)}
    spans = [
        (fields[k].start, fields[k].end) for k in ("Name", "GaiaDR3", "Prob", "Gmag")
    ]
    names, source_ids, probabilities, g_mags = [], [], [], []
    # A line at a time: the file holds 1.3 M members of 1.2 kB.
    with gzip.open(directory / MEMBERS_FILE, "rt", encoding="latin-1") as handle:
        for line in handle:
            name, source_id, probability, g_mag = (line[a:b] for a, b in spans)
            names.append(name.strip())
            source_ids.append(int(source_id))
            probabilities.append(float(probability))
            g_mags.append(float(g_mag) if g_mag.strip() else np.nan)
    return _kept(
        "Hunt & Reffert members",
        [(*release, id_) for id_ in ids],
        pa.array(names, pa.string()),
        np.array(source_ids, np.int64),
        np.array(probabilities, np.float64),
        np.array(g_mags, np.float64),
    )


def ucc(
    release: tuple[str, str], ids: Sequence[str], path: Path = UCC_MEMBERS_PATH
) -> Members:
    """The members of the clusters `ids` of the UCC, keyed by `name`."""
    table = pq.read_table(path, columns=["name", "Source", "probs", "Gmag"])
    return _kept(
        "UCC members",
        [(*release, id_) for id_ in ids],
        table["name"].combine_chunks(),
        table["Source"].to_numpy(),
        table["probs"].to_numpy(),
        floats(table, "Gmag"),
    )


def file_names(stem: str) -> list[str]:
    """The names that a file of Vasiliev & Baumgardt can give, as
    `NGC_104_47Tuc`: the whole name, then its leading runs of words, then
    its trailing runs, longer runs first. A run of one word needs a letter
    and a digit, as `47Tuc`."""
    words = stem.split("_")
    runs = [words[:n] for n in range(len(words), 0, -1)]
    runs += [words[n:] for n in range(1, len(words))]
    found = [
        " ".join(run)
        for run in runs
        if len(run) > 1
        or len(words) == 1
        or (_LETTER.search(run[0]) and _DIGIT.search(run[0]))
    ]
    return list(dict.fromkeys(found))


def _numbers(text: pa.ChunkedArray) -> np.ndarray:
    """Floats from padded text, NaN for a blank."""
    trimmed = pc.utf8_trim_whitespace(text)
    blank = pc.equal(trimmed, "")
    found = pc.cast(
        pc.if_else(blank, pa.scalar(None, pa.string()), trimmed), pa.float64()
    )
    return found.fill_null(np.nan).to_numpy()


def vasiliev_baumgardt(
    matcher: ClusterMatcher,
    catalogues: Collection[tuple[str, str]],
    path: Path = VASILIEV_BAUMGARDT_PATH,
) -> Members:
    """The members of each globular cluster that `matcher` finds by the
    name of its file, among the clusters that `catalogues` minted."""
    clusters: list[CrossId] = []
    cluster, source_ids, probabilities, g_mags = [], [], [], []
    unknown = []
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.startswith(_CATALOGUES):
                continue
            stem = Path(info.filename).stem
            found = matcher.named(file_names(stem), catalogues)
            if found is None:
                unknown.append(stem)
                continue
            table = csv.read_csv(
                io.BytesIO(archive.read(info)),
                read_options=csv.ReadOptions(
                    skip_rows=1, autogenerate_column_names=True
                ),
                parse_options=csv.ParseOptions(delimiter="\t"),
                convert_options=csv.ConvertOptions(
                    include_columns=[_SOURCE_ID, _G_MAG, _PROBABILITY],
                    column_types={
                        _SOURCE_ID: pa.int64(),
                        _G_MAG: pa.string(),
                        _PROBABILITY: pa.string(),
                    },
                ),
            )
            cluster.append(np.full(table.num_rows, len(clusters), np.int32))
            clusters.append(found)
            source_ids.append(table[_SOURCE_ID].to_numpy())
            probabilities.append(_numbers(table[_PROBABILITY]))
            g_mags.append(_numbers(table[_G_MAG]))
    if unknown:
        logger.warning(
            "Vasiliev & Baumgardt: %d files name no cluster, so their stars"
            " link nothing: %s",
            len(unknown),
            unknown,
        )
    every = np.concatenate([np.zeros(0, np.int32), *cluster])
    probability = np.concatenate([np.zeros(0), *probabilities])
    member = probability >= MIN_PROBABILITY
    logger.info(
        "Vasiliev & Baumgardt members: %d of %d stars of %d clusters are"
        " members at probability %.2f",
        int(member.sum()),
        every.size,
        len(clusters),
        MIN_PROBABILITY,
    )
    return Members(
        "Vasiliev & Baumgardt members",
        clusters,
        every[member],
        np.concatenate([np.zeros(0, np.int64), *source_ids])[member],
        probability[member],
        np.concatenate([np.zeros(0), *g_mags])[member],
    )


def parents(lists: Sequence[Members]) -> Parents:
    """One link per star, to its cluster of highest probability, with the
    star's G."""
    clusters = [cluster for members in lists for cluster in members.clusters]
    offsets = np.cumsum([0, *(len(members.clusters) for members in lists)])
    cluster = np.concatenate(
        [np.zeros(0, np.int64)]
        + [m.cluster + offset for m, offset in zip(lists, offsets.tolist())]
    )
    source_id = np.concatenate([np.zeros(0, np.int64), *(m.source_id for m in lists)])
    probability = np.concatenate([np.zeros(0), *(m.probability for m in lists)])
    g_mag = np.concatenate([np.zeros(0), *(m.g_mag for m in lists)])
    rank = np.concatenate(
        [np.zeros(0, np.int64)]
        + [np.full(m.source_id.size, at) for at, m in enumerate(lists)]
    )
    order = np.lexsort((rank, -probability, source_id))
    first = order[np.unique(source_id[order], return_index=True)[1]]
    logger.info(
        "Cluster members: %d stars, one link each, from %d listings; %d"
        " listings lose to a higher probability",
        first.size,
        source_id.size,
        source_id.size - first.size,
    )
    parts = np.array(clusters, dtype=object).reshape(-1, 3)[cluster[first]]
    child = [pa.repeat(pa.scalar(part, pa.string()), first.size) for part in GAIA_DR3]
    child.append(pc.cast(pa.array(source_id[first]), pa.string()))
    parent = [pa.array(parts[:, at], pa.string()) for at in range(3)]
    links = pa.table(
        [
            pa.StructArray.from_arrays(child, fields=list(CROSS_ID)),
            pa.StructArray.from_arrays(parent, fields=list(CROSS_ID)),
        ],
        schema=PARENTS,
    )
    return Parents("cluster members", links, mags=g_mag[first])
