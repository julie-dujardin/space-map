/**
 * The catalogues and databases that the object panel and the data page credit
 * by key.
 */
import * as m from '#lib/paraglide/messages.js';

export interface Provider {
	/** The provider's homepage: an object's own entry there goes in the panel's
	 *  Links section. */
	url: string;
	name: () => string;
	/** What this provider contributed. Not derivable from the key: the
	 *  surface colour is credited for the colour, not for the tool. */
	role: () => string;
}

export type ProviderKey =
	| 'celestrak'
	| 'iau-naming'
	| 'johnston'
	| 'jonathan'
	| 'jpl-satellite-discovery'
	| 'jpl-satellite-physical'
	| 'mpc'
	| 'mpc-observatories'
	| 'nasa-dsn'
	| 'nasa-exoplanet-archive'
	| 'openstreetmap'
	| 'pydsn'
	| 'sbdb'
	| 'ssodnet'
	| 'truecolortools'
	| 'wikidata';

export const PROVIDERS: Record<ProviderKey, Provider> = {
	wikidata: {
		url: 'https://www.wikidata.org/',
		name: m.source_wikidata_name,
		role: m.source_wikidata_role
	},
	sbdb: {
		url: 'https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html',
		name: m.source_sbdb_name,
		role: m.source_sbdb_role
	},
	truecolortools: {
		url: 'https://github.com/Askaniy/TrueColorTools',
		name: m.source_truecolortools_name,
		role: m.source_surface_colour_role
	},
	'jpl-satellite-discovery': {
		url: 'https://ssd.jpl.nasa.gov/sats/discovery.html',
		name: m.source_jpl_satellite_discovery_name,
		role: m.source_jpl_satellite_discovery_role
	},
	'jpl-satellite-physical': {
		url: 'https://ssd.jpl.nasa.gov/sats/phys_par/',
		name: m.source_jpl_satellite_physical_name,
		role: m.source_jpl_satellite_physical_role
	},
	ssodnet: {
		url: 'https://ssp.imcce.fr/webservices/ssodnet/',
		name: m.source_ssodnet_name,
		role: m.source_ssodnet_physical_role
	},
	johnston: {
		url: 'https://www.johnstonsarchive.net/astro/asteroidmoons.html',
		name: m.source_johnston_name,
		role: m.source_johnston_role
	},
	mpc: {
		url: 'https://www.minorplanetcenter.net/',
		name: m.source_mpc_name,
		role: m.source_mpc_role
	},
	'mpc-observatories': {
		url: 'https://www.minorplanetcenter.net/iau/lists/ObsCodesF.html',
		name: m.source_mpc_name,
		role: m.source_observatory_positions_role
	},
	'nasa-exoplanet-archive': {
		url: 'https://exoplanetarchive.ipac.caltech.edu/',
		name: m.source_nasa_exoplanet_archive_name,
		role: m.source_nasa_exoplanet_archive_role
	},
	'nasa-dsn': {
		url: 'https://eyes.nasa.gov/apps/dsn-now/dsn.html',
		name: m.network_dsn,
		role: m.source_dsn_role
	},
	pydsn: {
		url: 'https://bsky.app/profile/dsn-status.bot.country',
		name: m.source_pydsn_name,
		role: m.source_pydsn_role
	},
	openstreetmap: {
		url: 'https://www.openstreetmap.org/copyright',
		name: m.source_openstreetmap_name,
		role: m.source_observatory_positions_role
	},
	'iau-naming': {
		url: 'https://planetarynames.wr.usgs.gov/',
		name: m.source_iau_naming_name,
		role: m.source_iau_naming_role
	},
	celestrak: {
		url: 'https://celestrak.org/satcat/',
		name: m.source_celestrak_name,
		role: m.source_celestrak_role
	},
	jonathan: {
		url: 'https://planet4589.org/space/',
		name: m.source_jonathan_space_report_name,
		role: m.source_jonathan_space_report_role
	}
};
