"""Download the Gaia DR4 astrophysical parameters of the positionable stars.

DR4 has no `astrophysical_parameters` table. Its parameters are in one table
per kind of input spectrum or module:
- `ap_xp`: GSP-Phot and FLAME from the XP spectra, and the spectral type of
  ESP-ELS. Every `*_gspphot` column is here; `gaia_source` has only the best
  module's Teff, log g, [M/H] and extinction.
- `ap_rvs`: GSP-Spec and FLAME from the RVS spectra. `ap_chem` has the
  abundances of the same stars, so its [Fe/M] is joined.
- `ap_hot`: ESP-HS, for hot stars.
- `ap_emission`: the emission-line class of ESP-ELS.

Each provider keeps the rows of the stars that `gaia_source` kept, and the
columns that the DR3 ingest reads, by their DR4 names. GSP-Spec also gives
its calibrated values.

Writes, below sources/stars/gaia/gdr4/<table>/:
- <table>_<region>.parquet   the kept rows of one region
- columns.json     type, unit and description of each column
- _files.json      the written files, with the size and MD5 of their upstream
- metadata.json

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

from typing import ClassVar

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.providers.stars.gaia_dr4 import RELEASE
from space_map_data.download.providers.stars.gaia_source import KeptStarsDownloader

BOUNDS = ("", "_lower", "_upper")


def _bounded(*names: str, suffix: str = "") -> tuple[str, ...]:
    return tuple(f"{name}{suffix}{bound}" for name in names for bound in BOUNDS)


def flame(run: str) -> tuple[str, ...]:
    """The columns of one FLAME run, whose names end in `run`."""
    return (
        *_bounded(
            *(f"{name}_flame{run}" for name in ("radius", "lum", "mass", "age")),
            f"gravredshift_flame{run}",
        ),
        f"bc_flame{run}",
        f"evolstage_flame{run}",
        f"flags_flame{run}",
    )


GSPPHOT_COLUMNS = (
    *_bounded(
        *(
            f"{name}_gspphot"
            for name in (
                "teff",
                "radius",
                "logg",
                "mh",
                "distance",
                "azero",
                "ag",
                "ebpminrp",
            )
        )
    ),
    "libname_gspphot",
)
AP_XP_COLUMNS = (
    "source_id",
    *GSPPHOT_COLUMNS,
    *flame(""),
    "spectraltype_espels",
    "flags_espels_spectraltype",
)

GSPSPEC_COLUMNS = (
    *_bounded("mh_gspspec", "logg_gspspec"),
    # The calibrated bounds are named `<name>_lower_calib`.
    *(
        f"{name}_gspspec{bound}_calib"
        for name in ("teff", "logg", "mh")
        for bound in BOUNDS
    ),
    "flags_gspspec",
)
AP_RVS_COLUMNS = ("source_id", *GSPSPEC_COLUMNS, *flame("_spec"))
# Here the calibrated bounds are named `<name>_calib_lower`.
AP_CHEM_COLUMNS = (
    "source_id",
    *_bounded("fem_gspspec"),
    *_bounded("fem_gspspec", suffix="_calib"),
)

AP_HOT_COLUMNS = (
    "source_id",
    "teff_esphs",
    "teff_esphs_uncertainty",
    "logg_esphs",
    "logg_esphs_uncertainty",
    "flags_esphs",
)
AP_EMISSION_COLUMNS = ("source_id", "classlabel_espels", "flags_espels_classlabel")


class GaiaApXpDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_AP_XP
    observers = (Observer(id=spacecraft_ids.GAIA, instrument="BP/RP"),)
    table_path = f"{RELEASE}/ap_xp"
    columns = AP_XP_COLUMNS


class GaiaApRvsDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_AP_RVS
    observers = (Observer(id=spacecraft_ids.GAIA, instrument="RVS"),)
    table_path = f"{RELEASE}/ap_rvs"
    columns = AP_RVS_COLUMNS
    # ap_chem has a row for each star of ap_rvs, so a region it lacks waits.
    joins: ClassVar[dict[str, tuple[str, ...]]] = {"ap_chem": AP_CHEM_COLUMNS}


class GaiaApHotDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_AP_HOT
    observers = (Observer(id=spacecraft_ids.GAIA, instrument="BP/RP"),)
    table_path = f"{RELEASE}/ap_hot"
    columns = AP_HOT_COLUMNS


class GaiaApEmissionDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_AP_EMISSION
    observers = (Observer(id=spacecraft_ids.GAIA, instrument="BP/RP"),)
    table_path = f"{RELEASE}/ap_emission"
    columns = AP_EMISSION_COLUMNS
