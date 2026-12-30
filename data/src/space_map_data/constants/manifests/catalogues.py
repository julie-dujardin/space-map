"""Catalogue download manifests, one YAML file for each object class.

An entry names one published catalogue, its reuse terms and where its files
are. The fields:

- `key`: directory name of the catalogue, a lower-case slug.
- `title`, `reference`: the name of the catalogue and the paper to cite.
- `license`: the licence the source states; `Credit only` with the wording
  of terms that ask for nothing but credit, which may come from the source,
  its article or its host (the CDS legal page, for a CDS copy); else
  `None stated`.
- `terms_url`: the page that carries that wording.
- `page_url`: the page of the catalogue, which its credit links. Absent means
  its CDS page for a `cds` entry, else `terms_url`.
- `distribution`: who may serve data made from the catalogue. `open`,
  `non-commercial` and `site-only` are the tiers of the texture manifests.
  Terms that ask only for credit are `open`, since every source is credited,
  unless the source carries data under stricter terms, such as Gaia values
  (CC BY-NC 3.0 IGO).
- `makers`: the countries of the makers. A source that states no licence
  names them, and they set its tier. It is `open` when every maker is outside
  the EEA, the UK, Russia and South Korea, because no database right covers
  it there. Else it is `non-commercial` or `site-only`.
- `distribution_reason`: why a source that states no licence has another
  tier than its makers give, such as a database right that ran out, or an
  export that serves no value of it.

`check_makers` holds the makers rule. The terms that providers keep in code
pass through it too.
- `cds`: `catalogue` is the CDS identifier, `files` the files to take.
- `zenodo`: `record` is the record number, `files` the files to take. No
  `files` takes every file.
- `urls`: plain URLs. An item is a URL, or a mapping with `url` and the
  optional `name`, `method`, `data` (form fields of a POST), `records`
  (the lines of the file that are not blank and not `#` headlines) and
  `attachment` (true: the host labels the file text/html and sends it as an
  attachment; the fetch then checks the file's type by its name). When one
  item is a POST, the items are always fetched together and in order,
  because the form answer and the files it makes share one session.
- `legacy_bricks`: bricks of a Legacy Surveys data release. `release` is
  its directory (`dr11`), `files` the coadd files of each brick (`image-g`,
  `maskbits`, ...), `north` and `south` the brick names of each region, and
  `list` a gzip file beside the manifests with more of them, one
  `<region> <brick>` line each (`image_set.write`). Each brick also gives its
  Tractor catalogue. They load as `urls`, each file in the folder of the
  brick's first three digits, as the release stores them.
- `sdss_frames`: calibrated SDSS frames (`frame-<band>-<run>-<camcol>-<field>`).
  `release` and `rerun` are the data release and the photometric rerun,
  `bands` the filters, and `runs` the drift scans: each a `run`, its
  `camcols` and its `fields` as a first and last number. They load as
  `urls`, each file in the folder `<run>/<camcol>`.
- `refresh_days`: for a catalogue that changes. Absent means fetch once.
- `observers`: the spacecraft whose observations the catalogue is made from
  (`check_observers`).

A file name is used once in an entry. `ReadMe` and `record.json` are taken.
"""

import gzip
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from space_map_data.constants.manifests import Observer, check_observers

MANIFESTS_DIR = Path(__file__).parent / "catalogues"

# `undecided` is cleared for no export. A source that states no licence
# never has it: its makers decide.
DISTRIBUTIONS = frozenset({"open", "non-commercial", "site-only", "undecided"})
# The places of a sui generis database right: the EEA, where the EU Database
# Directive applies, the UK, Russia, and South Korea (its Copyright Act
# protects database producers).
DATABASE_RIGHT = frozenset(
    {
        "Austria",
        "Belgium",
        "Bulgaria",
        "Croatia",
        "Cyprus",
        "Czechia",
        "Denmark",
        "Estonia",
        "Finland",
        "France",
        "Germany",
        "Greece",
        "Hungary",
        "Iceland",
        "Ireland",
        "Italy",
        "Latvia",
        "Liechtenstein",
        "Lithuania",
        "Luxembourg",
        "Malta",
        "Netherlands",
        "Norway",
        "Poland",
        "Portugal",
        "Romania",
        "Slovakia",
        "Slovenia",
        "South Korea",
        "Spain",
        "Sweden",
        "United Kingdom",
        "Russia",
    }
)
# Named so that a misspelt member state is refused, not taken as outside.
OUTSIDE_DATABASE_RIGHT = frozenset(
    {
        "Argentina",
        "Armenia",
        "Australia",
        "Brazil",
        "Burkina Faso",
        "Canada",
        "Chile",
        "China",
        "Colombia",
        "Hong Kong",
        "India",
        "Israel",
        "Japan",
        "Mexico",
        "New Zealand",
        "Serbia",
        "South Africa",
        "Switzerland",
        "Taiwan",
        "Turkey",
        "Ukraine",
        "United Arab Emirates",
        "United States",
    }
)
_NO_LICENCE = "None stated"
# The provider writes these two files itself.
_PROVIDER_FILES = frozenset({"ReadMe", "record.json"})

_KEY = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_TEXT_FIELDS = ("title", "reference", "license", "terms_url", "distribution")
_FIELDS = frozenset(
    {
        "key",
        *_TEXT_FIELDS,
        "page_url",
        "makers",
        "distribution_reason",
        "cds",
        "zenodo",
        "urls",
        "legacy_bricks",
        "sdss_frames",
        "refresh_days",
        "observers",
    }
)
# CDS's terms page is the same for all of its catalogues.
CDS_PAGE_URL = "https://cdsarc.cds.unistra.fr/viz-bin/cat"
_URL_FIELDS = frozenset({"url", "name", "method", "data", "records", "attachment"})
LEGACY_URL = "https://portal.nersc.gov/cfs/cosmo/data/legacysurvey"
_LEGACY_FIELDS = frozenset({"release", "files", "north", "south", "list"})
# The brick list of the level-2 image set (`image_set.write`).
BRICK_LIST = MANIFESTS_DIR / "legacy-dr11-bricks.txt.gz"
SDSS_URL = "https://data.sdss.org/sas"
_SDSS_FIELDS = frozenset({"release", "rerun", "bands", "runs"})
_SDSS_RUN_FIELDS = frozenset({"run", "camcols", "fields"})


@dataclass(frozen=True)
class RemoteFile:
    """One file at a plain URL."""

    url: str
    name: str
    method: str = "GET"
    data: tuple[tuple[str, str], ...] = ()
    records: int | None = None
    attachment: bool = False


@dataclass(frozen=True)
class CdsFiles:
    """Files of one catalogue in the CDS archive."""

    catalogue: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class ZenodoFiles:
    """Files of one Zenodo record. No names means every file."""

    record: int
    files: tuple[str, ...] = ()


@dataclass(frozen=True)
class Catalogue:
    key: str
    title: str
    reference: str
    license: str
    terms_url: str
    page_url: str
    distribution: str
    cds: CdsFiles | None = None
    zenodo: ZenodoFiles | None = None
    urls: tuple[RemoteFile, ...] = ()
    # The upstream changes. Fetch it again after this many days.
    refresh_days: int | None = None
    makers: tuple[str, ...] = ()
    distribution_reason: str | None = None
    observers: tuple[Observer, ...] = ()


def load_catalogues(group: str) -> list[Catalogue]:
    """The catalogues of one object class, in manifest order."""
    manifest = MANIFESTS_DIR / f"{group}.yaml"
    entries = (yaml.safe_load(manifest.read_text()) or {}).get("catalogues") or []
    catalogues = [_catalogue(entry, manifest.name) for entry in entries]
    repeated = _repeated(catalogue.key for catalogue in catalogues)
    if repeated:
        raise ValueError(f"{manifest.name}: repeated keys {repeated}")
    return catalogues


def _catalogue(entry: dict, manifest: str) -> Catalogue:
    key = entry.get("key")
    where = f"{manifest}: {key!r}"
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError(f"{where}: the key must be a lower-case slug")
    unknown = sorted(set(entry) - _FIELDS)
    if unknown:
        raise ValueError(f"{where}: unknown fields {unknown}")
    for field in _TEXT_FIELDS:
        if not isinstance(entry.get(field), str) or not entry[field]:
            raise ValueError(f"{where}: `{field}` is missing")
    if entry["distribution"] not in DISTRIBUTIONS:
        raise ValueError(f"{where}: unknown distribution {entry['distribution']!r}")
    reason = entry.get("distribution_reason")
    if reason is not None and (not isinstance(reason, str) or not reason):
        raise ValueError(f"{where}: `distribution_reason` must be text")
    makers = check_makers(entry, where)
    refresh_days = entry.get("refresh_days")
    if refresh_days is not None and (
        not isinstance(refresh_days, int) or refresh_days < 1
    ):
        raise ValueError(f"{where}: `refresh_days` must be a whole number of days")

    cds = entry.get("cds")
    zenodo = entry.get("zenodo")
    urls = tuple(_remote_file(item, where) for item in entry.get("urls") or [])
    if entry.get("legacy_bricks"):
        urls += _legacy_bricks(entry["legacy_bricks"], where)
    if entry.get("sdss_frames"):
        urls += _sdss_frames(entry["sdss_frames"], where)
    if not (cds or zenodo or urls):
        raise ValueError(f"{where}: no `cds`, `zenodo` or `urls`")
    catalogue = Catalogue(
        key=key,
        title=entry["title"],
        reference=entry["reference"],
        license=entry["license"],
        terms_url=entry["terms_url"],
        page_url=entry.get("page_url")
        or (f"{CDS_PAGE_URL}/{cds['catalogue']}" if cds else entry["terms_url"]),
        distribution=entry["distribution"],
        cds=CdsFiles(cds["catalogue"], tuple(cds["files"])) if cds else None,
        zenodo=(
            ZenodoFiles(int(zenodo["record"]), tuple(zenodo.get("files") or ()))
            if zenodo
            else None
        ),
        urls=urls,
        refresh_days=refresh_days,
        makers=makers,
        distribution_reason=reason,
        observers=check_observers(entry, where),
    )
    names = [remote.name for remote in urls]
    if catalogue.cds is not None:
        names += catalogue.cds.files
    if catalogue.zenodo is not None:
        names += catalogue.zenodo.files
    repeated = _repeated(names)
    if repeated:
        raise ValueError(f"{where}: repeated file names {repeated}")
    taken = sorted(_PROVIDER_FILES.intersection(names))
    if taken:
        raise ValueError(f"{where}: the provider writes {taken} itself")
    return catalogue


def check_makers(terms: Mapping, where: str) -> tuple[str, ...]:
    """The makers' countries of a manifest entry or of a provider's terms,
    checked against the tier they give. A `license` of None states none."""
    makers = terms.get("makers") or []
    if not isinstance(makers, list) or not all(isinstance(m, str) for m in makers):
        raise ValueError(f"{where}: `makers` must be a list of countries")
    unknown = sorted(set(makers) - DATABASE_RIGHT - OUTSIDE_DATABASE_RIGHT)
    if unknown:
        raise ValueError(f"{where}: unknown countries {unknown} in `makers`")
    license = terms["license"]
    if license is not None and not license.startswith(_NO_LICENCE):
        return tuple(makers)
    if not makers:
        raise ValueError(f"{where}: a source that states no licence names `makers`")
    if terms["distribution"] == "undecided":
        raise ValueError(f"{where}: the makers decide the tier, not `undecided`")
    ruled_open = DATABASE_RIGHT.isdisjoint(makers)
    if (terms["distribution"] == "open") != ruled_open and not terms.get(
        "distribution_reason"
    ):
        tier = "open" if ruled_open else "non-commercial"
        raise ValueError(
            f"{where}: its makers give `{tier}`; `distribution_reason` must say"
            " why the tier differs"
        )
    return tuple(makers)


def _remote_file(item: str | dict, where: str) -> RemoteFile:
    if isinstance(item, str):
        return RemoteFile(url=item, name=_last_segment(item))
    unknown = sorted(set(item) - _URL_FIELDS)
    if unknown:
        raise ValueError(f"{where}: unknown URL fields {unknown}")
    url = item["url"]
    records = item.get("records")
    # YAML reads `true` as a bool, which is an int.
    if records is not None and (type(records) is not int or records < 1):
        raise ValueError(f"{where}: `records` must be a whole number of lines")
    attachment = item.get("attachment", False)
    if type(attachment) is not bool:
        raise ValueError(f"{where}: `attachment` must be true or false")
    return RemoteFile(
        url=url,
        name=item.get("name") or _last_segment(url),
        method=item.get("method", "GET"),
        data=tuple((item.get("data") or {}).items()),
        records=records,
        attachment=attachment,
    )


def _legacy_bricks(bricks: dict, where: str) -> tuple[RemoteFile, ...]:
    unknown = sorted(set(bricks) - _LEGACY_FIELDS)
    if unknown:
        raise ValueError(f"{where}: unknown `legacy_bricks` fields {unknown}")
    for name in ("release", "files"):
        if not bricks.get(name):
            raise ValueError(f"{where}: `legacy_bricks.{name}` is missing")
    region_of = {}
    named = [(r, b) for r in ("north", "south") for b in bricks.get(r) or []]
    if bricks.get("list"):
        with gzip.open(MANIFESTS_DIR / bricks["list"], "rt", encoding="ascii") as f:
            for line in f:
                if line.strip():
                    region, brick = line.split()
                    named.append((region, brick))
    if not named:
        raise ValueError(f"{where}: `legacy_bricks` names no bricks")
    for region, brick in named:
        if region not in ("north", "south"):
            raise ValueError(f"{where}: brick {brick} of no region ({region})")
        if region_of.setdefault(brick, region) != region:
            raise ValueError(f"{where}: brick {brick} named in north and south")
    base = f"{LEGACY_URL}/{bricks['release']}"
    out = []
    for brick, region in sorted(region_of.items()):
        folder = f"{base}/{region}"
        out += [
            RemoteFile(
                f"{folder}/coadd/{brick[:3]}/{brick}/{name}", f"{brick[:3]}/{name}"
            )
            for name in (
                f"legacysurvey-{brick}-{file}.fits.fz" for file in bricks["files"]
            )
        ]
        name = f"tractor-{brick}.fits"
        out.append(
            RemoteFile(f"{folder}/tractor/{brick[:3]}/{name}", f"{brick[:3]}/{name}")
        )
    return tuple(out)


def _sdss_frames(frames: dict, where: str) -> tuple[RemoteFile, ...]:
    unknown = sorted(set(frames) - _SDSS_FIELDS)
    if unknown:
        raise ValueError(f"{where}: unknown `sdss_frames` fields {unknown}")
    for name in sorted(_SDSS_FIELDS):
        if not frames.get(name):
            raise ValueError(f"{where}: `sdss_frames.{name}` is missing")
    bands = sorted(set(frames["bands"]) - set("ugriz"))
    if bands:
        raise ValueError(f"{where}: SDSS has no bands {bands}")
    base = f"{SDSS_URL}/{frames['release']}/eboss/photoObj/frames/{frames['rerun']}"
    out = []
    for scan in frames["runs"]:
        if set(scan) != _SDSS_RUN_FIELDS:
            raise ValueError(f"{where}: an SDSS run needs {sorted(_SDSS_RUN_FIELDS)}")
        run = scan["run"]
        if len(scan["fields"]) != 2:
            raise ValueError(f"{where}: run {run} needs `fields` as [first, last]")
        first, last = scan["fields"]
        if first > last:
            raise ValueError(f"{where}: run {run} has fields {first} to {last}")
        for camcol in scan["camcols"]:
            for field in range(first, last + 1):
                for band in frames["bands"]:
                    name = f"frame-{band}-{run:06d}-{camcol}-{field:04d}.fits.bz2"
                    out.append(
                        RemoteFile(
                            f"{base}/{run}/{camcol}/{name}", f"{run}/{camcol}/{name}"
                        )
                    )
    return tuple(out)


def _last_segment(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def _repeated(names) -> list[str]:
    return sorted(name for name, count in Counter(names).items() if count > 1)
