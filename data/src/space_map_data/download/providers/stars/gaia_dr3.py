"""The layout of the Gaia DR3 chunks that `gaia_dr3_source` writes.

DR4 stars link to DR3 stars by DR3 source id, so the DR4 download and the
extrasolar ingest read these chunks.

A chunk name gives a closed range of HEALPix level-8 pixels, and
source_id >> 43 is the level-8 pixel of a source.
"""

import re

RELEASE = "gdr3"
TABLE_PATH = f"{RELEASE}/gaia_source"
CHUNK_PREFIX = "GaiaSource_"
PIXEL_LEVEL = 8
PIXEL_SHIFT = 43
_PIXELS = re.compile(r"_(\d+)-(\d+)\.(?:csv\.gz|parquet)$")

# The columns of the DR3 positionable chunks. The dropped columns are pipeline
# diagnostics, correlations, fluxes that duplicate the magnitudes, and angles
# that follow from ra and dec.
COLUMNS = (
    "source_id",
    "ra",
    "ra_error",
    "dec",
    "dec_error",
    "parallax",
    "parallax_error",
    "parallax_over_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
    "radial_velocity",
    "radial_velocity_error",
    "rv_nb_transits",
    "rv_expected_sig_to_noise",
    "vbroad",
    "vbroad_error",
    "phot_g_mean_mag",
    "phot_bp_mean_mag",
    "phot_rp_mean_mag",
    "phot_g_mean_flux_over_error",
    "phot_bp_mean_flux_over_error",
    "phot_rp_mean_flux_over_error",
    "phot_bp_rp_excess_factor",
    "grvs_mag",
    "grvs_mag_error",
    # Enough to apply a published astrometric quality filter later.
    "ruwe",
    "astrometric_params_solved",
    "astrometric_excess_noise",
    "astrometric_excess_noise_sig",
    "visibility_periods_used",
    "ipd_frac_multi_peak",
    "ipd_gof_harmonic_amplitude",
    "duplicated_source",
    # Inputs of the parallax zero-point correction.
    "nu_eff_used_in_astrometry",
    "pseudocolour",
    "phot_variable_flag",
    "non_single_star",
    "in_qso_candidates",
    "in_galaxy_candidates",
    "has_xp_continuous",
    "has_xp_sampled",
    "has_rvs",
    "has_epoch_photometry",
    "has_epoch_rv",
    "classprob_dsc_combmod_quasar",
    "classprob_dsc_combmod_galaxy",
    "classprob_dsc_combmod_star",
    "teff_gspphot",
    "teff_gspphot_lower",
    "teff_gspphot_upper",
    "logg_gspphot",
    "logg_gspphot_lower",
    "logg_gspphot_upper",
    "mh_gspphot",
    "mh_gspphot_lower",
    "mh_gspphot_upper",
    "distance_gspphot",
    "distance_gspphot_lower",
    "distance_gspphot_upper",
    "azero_gspphot",
    "azero_gspphot_lower",
    "azero_gspphot_upper",
    "ag_gspphot",
    "ag_gspphot_lower",
    "ag_gspphot_upper",
    "ebpminrp_gspphot",
    "ebpminrp_gspphot_lower",
    "ebpminrp_gspphot_upper",
    "libname_gspphot",
)


def pixel_range(chunk: str) -> tuple[int, int]:
    """The level-8 pixels of a chunk, from its name, as a closed range."""
    match = _PIXELS.search(chunk)
    if match is None:
        raise ValueError(f"{chunk} names no pixel range")
    return int(match[1]), int(match[2])
