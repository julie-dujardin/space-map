/**
 * The catalogues behind a star's records and a planet's: the name of each
 * source a column names, and the export's credit for each catalogue that gave
 * the values a panel shows. A credit is picked by its source page, which the
 * export writes once per catalogue. A value from the literature table cites
 * its paper, from the star's object entry.
 */

import * as m from '#lib/paraglide/messages.js';
import {
	extrasolarAllowed,
	fetchExtrasolarMetadata,
	inSceneCredits,
	isGalaxyCredit,
	isStarCredit,
	isWikidataCredit,
	LITERATURE_PAGE,
	MIST_PAGE,
	type ExtrasolarCredit,
	type ExtrasolarMetadata
} from '#lib/fetch/extrasolar/files.ts';
import { CURATED_TIER, INTERIOR_SLUG, type StarInterior } from '#lib/fetch/extrasolar/interior.ts';
import {
	BLACK_HOLE_MASS_SLUG,
	LITERATURE,
	RELATION,
	STAR_SYSTEMS,
	SYSTEM_SLUG,
	ULX_SLUG,
	X_RAY_BINARY_SLUG,
	X_RAY_BINARY_SOURCES,
	astrometricOrbit,
	homeRow,
	starDistance,
	type ExtrasolarRecord,
	type StarDistance,
	type TableRow
} from '#lib/fetch/extrasolar/lookup.ts';
import type { HostDistance } from '#lib/fetch/extrasolar/galaxies.ts';
import {
	cloudAt,
	cloudDepth,
	surfaceWorks,
	systemDepth,
	type CloudDepth
} from '#lib/fetch/extrasolar/magellanic.ts';
import { isStarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import type { Planet } from '#lib/fetch/extrasolar/planets.ts';
import {
	citations,
	systemRoot,
	type SystemCitation,
	type SystemNode
} from '#lib/fetch/extrasolar/systems.ts';
import type { GlobalObjectData, ValueReference } from '#lib/fetch/objects/object-data.ts';
import {
	catalogueAge,
	literatureAge,
	starMass,
	type AgeCatalogue
} from '#lib/scene/starfield/record.ts';
import {
	REFERENCE_SECTIONS,
	type Credits,
	type Reference,
	type ReferenceSection
} from './credits-payload';

const SOURCE_NAMES: Record<string, () => string> = {
	'gaia-dr4': m.source_gaia_dr4_name,
	'hipparcos-2007': m.source_hipparcos_name,
	'hipparcos-1997': m.source_hipparcos_1997_name,
	'iau-wgsn': m.source_iau_wgsn_name,
	'gaia-dr4-gspphot': m.source_gaia_dr4_gspphot_name,
	'gaia-dr4-flame': m.source_gaia_dr4_flame_name,
	'gaia-dr4-flame-spec': m.source_gaia_dr4_flame_spec_name,
	'gaia-dr4-gspspec': m.source_gaia_dr4_gspspec_name,
	'gaia-dr4-nss': m.source_gaia_dr4_nss_name,
	'pastel-2020': m.source_pastel_name,
	jmdc: m.source_jmdc_name,
	'apogee-dr17': m.source_apogee_dr17_name,
	'lamost-dr10': m.source_lamost_dr10_name,
	'gcvs-5.1': m.source_gcvs_name,
	spicy: m.source_spicy_name,
	'atnf-psrcat': m.source_atnf_name,
	'mcgill-magnetars': m.source_mcgill_magnetars_name,
	'fast-gpps': m.source_fast_gpps_name,
	'gentile-fusillo-2021': m.source_gentile_fusillo_2021_name,
	'obrien-2024': m.source_obrien_2024_name,
	'desi-dr1-white-dwarfs': m.source_desi_dr1_white_dwarfs_name,
	'vincent-2024': m.source_vincent_2024_name,
	'fortin-lmxb': m.source_fortin_lmxb_name,
	'fortin-hmxb': m.source_fortin_hmxb_name,
	watchdog: m.source_watchdog_name,
	blackcat: m.source_blackcat_name,
	xhip: m.source_xhip_name,
	simbad: m.source_simbad_name,
	'simbad-hip': m.source_simbad_name,
	'simbad-parallax': m.source_simbad_name,
	wikidata: m.source_wikidata_name,
	'reyle-2021': m.source_reyle_2021_name,
	ultracoolsheet: m.source_ultracoolsheet_name,
	'hunt-reffert-2024': m.source_hunt_reffert_2024_name,
	'magellanic-clouds': m.source_magellanic_clouds_name,
	[STAR_SYSTEMS]: m.source_star_systems_name,
	[LITERATURE]: m.source_literature_name,
	msc: m.source_msc_name,
	wds: m.source_wds_name,
	orb6: m.source_orb6_name,
	sbx: m.source_sbx_name,
	'el-badry-2021': m.source_el_badry_name,
	'gaia-dr4-orbits': m.source_gaia_dr4_nss_name,
	'planet-catalogues': m.source_planet_catalogues_name,
	'simbad-type': m.source_simbad_name,
	'nasa-exoplanet-archive': m.source_nasa_exoplanet_archive_name,
	'exoplanet-eu': m.source_exoplanet_eu_name,
	'open-exoplanet-catalogue': m.source_open_exoplanet_catalogue_name,
	'iau-nameexoworlds': m.source_nameexoworlds_name,
	// The inputs of an interior fit.
	'gaia-dr4-esphs': m.source_gaia_dr4_esphs_name,
	'host-star': m.source_planet_catalogues_name,
	'casagrande-2010': m.source_casagrande_2010_name,
	'flower-1996': m.source_flower_1996_name,
	radius: m.source_measured_radius_name,
	'mass-gravity': m.source_mass_gravity_name,
	'bolometric-correction': m.source_bolometric_correction_name,
	'riello-2021': m.source_riello_2021_name,
	// The catalogues of the galaxies, the star clusters and the groups.
	lvdb: m.star_xid_lvdb,
	lvg: m.star_xid_lvg,
	hecate: m.star_xid_hecate,
	'cosmicflows-4': m.star_xid_cosmicflows,
	'ned-lvs': m.star_xid_ned_lvs,
	'desi-dr1': m.star_xid_desi,
	'sdss-dr17': m.star_xid_sdss,
	allwise: m.source_allwise_name,
	'sga-2020': m.source_sga_2020_name,
	'salo-2015': m.source_salo_2015_name,
	'de-blok-2008': m.source_de_blok_2008_name,
	'oh-2015': m.source_oh_2015_name,
	'iye-2019': m.source_iye_2019_name,
	'buta-2015': m.source_buta_2015_name,
	'herrera-endoqui-2015': m.source_herrera_endoqui_2015_name,
	'nair-abraham-2010': m.source_nair_abraham_2010_name,
	openngc: m.source_openngc_name,
	'galaxy-zoo-desi': m.source_galaxy_zoo_desi_name,
	'pustilnik-2019': m.source_pustilnik_2019_name,
	desivast: m.source_desivast_name,
	'bass-dr2': m.source_bass_dr2_name,
	'3crr': m.source_3crr_name,
	'fermi-4lac-dr3': m.source_fermi_4lac_name,
	'roma-bzcat-5': m.source_roma_bzcat_name,
	'kourkchi-tully-2017': m.source_kourkchi_tully_2017_name,
	'tully-2015': m.source_tully_2015_name,
	'tempel-2017': m.star_xid_tempel,
	'abell-aco': m.star_xid_abell,
	'mcxc-ii': m.star_xid_mcxc,
	'planck-psz2': m.star_xid_psz2,
	'erass1-clusters': m.star_xid_erass1,
	mscc: m.star_xid_mscc,
	'einasto-2001': m.star_xid_einasto,
	baumgardt: m.star_xid_baumgardt,
	harris: m.star_xid_harris,
	mocadb: m.star_xid_mocadb,
	ucc: m.star_xid_ucc,
	quintana: m.star_xid_quintana,
	wright: m.star_xid_wright,
	'bica-2008': m.star_xid_bica_2008,
	'bica-2020': m.star_xid_bica_2020,
	'bologna-rbc': m.star_xid_bologna,
	huxor: m.star_xid_huxor,
	// The catalogues of the nebulae, the stars' parameters and the remnants.
	hash: m.source_hash_name,
	'wang-2025': m.source_wang_2025_name,
	'wise-hii': m.source_wise_hii_name,
	'dobashi-2005': m.source_dobashi_2005_name,
	'lynds-dark-1962': m.source_lynds_dark_1962_name,
	'lynds-bright-1965': m.source_lynds_bright_1965_name,
	'frew-2016': m.source_frew_2016_name,
	'deng-2026': m.source_deng_2026_name,
	'acker-1992': m.source_acker_1992_name,
	'magakian-2003': m.source_magakian_2003_name,
	'reipurth-1999': m.source_reipurth_1999_name,
	'barnard-1927': m.source_barnard_1927_name,
	'sharpless-1959': m.source_sharpless_1959_name,
	'green-2024': m.source_green_2024_name,
	'shen-2025': m.source_shen_2025_name,
	'ranasinghe-leahy-2022': m.source_ranasinghe_leahy_2022_name,
	'cederblad-1946': m.source_cederblad_1946_name,
	'van-den-bergh-1966': m.source_van_den_bergh_1966_name,
	'rcw-1960': m.source_rcw_1960_name,
	'van-den-bergh-herbst-1975': m.source_van_den_bergh_herbst_1975_name,
	'bozzetto-2017': m.source_bozzetto_2017_name,
	'maggi-2019': m.source_maggi_2019_name,
	'zucker-2020': m.source_zucker_2020_name,
	'reid-2019': m.source_reid_2019_name,
	'xiang-rix-2022': m.source_xiang_rix_2022_name,
	'apokasc-3': m.source_apokasc_3_name,
	'casagrande-2011': m.source_casagrande_2011_name,
	'david-hillenbrand-2015': m.source_david_hillenbrand_2015_name,
	'walton-2022-ulx': m.source_walton_2022_ulx_name,
	'stock-2018': m.source_stock_2018_name,
	'mamajek-hillenbrand-2008': m.source_mamajek_hillenbrand_2008_name,
	'van-den-bosch-2016': m.source_van_den_bosch_2016_name,
	'agn-black-hole-mass-database': m.source_agn_black_hole_mass_database_name
};

/** The catalogue a `*_source` column or a panel row names, as a reader knows it. */
export function starSourceName(source: string): string {
	return SOURCE_NAMES[source]?.() ?? source;
}

/** What identifies each catalogue's credit, in its source page. */
export const CREDIT_PAGES = {
	gaia: '/web/gaia/dr4',
	pastel: '/B/pastel',
	jmdc: '/II/345',
	simbad: '/simbad.cds.unistra.fr/',
	apogee: 'sdss4.org/dr17/irspec/',
	lamost: '/zenodo.14030249',
	lamostMStars: 'lamost.org/dr10/',
	gcvs: '//www.sai.msu.su/gcvs/',
	spicy: '/10.26131/IRSA556',
	atnf: '/research/pulsar/psrcat',
	mcgill: '/~pulsar/magnetar/',
	gpps: '/GPPS/GPPSnewPSR',
	ymw16: '/telegraphic/pygedm',
	gentileFusillo: '/J/MNRAS/508/3877',
	obrien: '/mnras/stad3773',
	desiWhiteDwarfs: '/phsdaj/WhiteDwarfs/',
	vincent: '/J/A+A/682/A5',
	fortinLmxb: '/LMXBwebcat/',
	fortinHmxb: '/HMXBwebcat/',
	watchdog: '/J/ApJS/222/15',
	blackcat: '/BlackCAT/',
	walton: '/J/MNRAS/509/1587',
	hipparcos: '/I/311',
	hipparcosPhotometry: '/I/239',
	xhip: '/V/137D',
	reyle: '/J/A+A/650/A201',
	ultracoolsheet: '/zenodo.4169085',
	huntReffert: '/J/A+A/686/A42',
	apokasc3: '/J/ApJS/276/69',
	xiangRix: '/J/other/Nat/603.599',
	davidHillenbrand: '/J/ApJ/804/146',
	mamajekHillenbrand: '/J/ApJ/687/1264',
	stock: '/J/A+A/616/A33',
	casagrande2011: '/J/A+A/530/A138',
	lmc: '/s41586-019-0999-4',
	smc: '/1538-4357/abbb2b',
	jacyszynDobrzeniecka2016: '/2016AcA....66..149J',
	jacyszynDobrzeniecka2017: '/2017AcA....67....1J',
	padoan2001: '/10.1086/321735',
	choi2018: '/1538-4357/aae083',
	saroon2022: '/0004-6361/202141435',
	nasaExoplanetArchive: '//exoplanetarchive.ipac.caltech.edu/',
	exoplanetEu: '//exoplanet.eu/',
	openExoplanetCatalogue: '/OpenExoplanetCatalogue/',
	nameExoWorlds: '//nameexoworlds.iau.org/',
	// ORB6's page is under the WDS's. The export lists the WDS first.
	wds: 'astro.gsu.edu/wds/',
	orb6: '/wds/orb6',
	msc: 'atokovin/stars/',
	sbx: '/sbx/',
	elBadry: '/zenodo.4435257',
	literature: LITERATURE_PAGE,
	starNames: '/star-names/',
	mist: MIST_PAGE,
	casagrande: '/10.1051/0004-6361/200913204',
	flower: '/10.1086/177785',
	torres: '/10.1088/0004-6256/140/5/1158',
	riello: '/10.1051/0004-6361/202039587',
	lvdb: '/apace7/local_volume_database',
	lvg: '/lv/lvgdb/',
	hecate: '//hecate.ia.forth.gr/',
	cosmicflows: '//edd.ifa.hawaii.edu/',
	nedLvs: '/NED::LVS/',
	desi: '//data.desi.lbl.gov/doc/releases/dr1/',
	sdss: '/dr17/spectro/',
	allwise: '/Missions/wise.html',
	sga: '//www.legacysurvey.org/sga/sga2020/',
	salo: '/J/ApJS/219/4',
	deBlok: '/abs/0810.2100',
	littleThings: '/J/AJ/149/180',
	iye: '/J/ApJ/886/133',
	buta: '/J/ApJS/217/32',
	herreraEndoqui: '/J/A+A/582/A86',
	nairAbraham: '/J/ApJS/186/427',
	openngc: '/mattiaverga/OpenNGC',
	galaxyZoo: '/records/8360385',
	pustilnik: '/J/MNRAS/482/4329',
	desivast: '/vac/dr1/desivast/',
	bass: '/J/ApJS/261/2',
	vanDenBosch: '/J/ApJ/831/134',
	agnMass: '/AGNmass/',
	threeCrr: '//3crr.extragalactic.info/',
	fermi4lac: '/4LACDR3/',
	bzcat: '/VII/274',
	kourkchiTully: '/J/ApJ/843/16',
	tully: '/J/AJ/149/171',
	tempel: '/J/A+A/602/A100',
	abell: '/VII/110A',
	mcxc: '/J/A+A/688/A187',
	psz2: '/J/A+A/594/A27',
	erass1: '/J/A+A/685/A106',
	mscc: '/J/MNRAS/445/4073',
	einasto: '/J/AJ/122/2222',
	flow: '//cosmicflows.iap.fr/',
	baumgardt: '/HolgerBaumgardt/globular/',
	harris: '/~harris/mwgc',
	ucc: '//ucc.ar',
	mocadb: '//mocadb.ca',
	quintana: '/J/MNRAS/549/G853',
	wright: '/NewAR/90.1549',
	bica2008: '/J/MNRAS/389/678',
	bica2020: '/J/AJ/159/82',
	bologna: '//www.bo.astro.it/M31/',
	huxor: '/abs/1404.5807'
} as const;

type CreditPage = keyof typeof CREDIT_PAGES;

/** The credit of the catalogue each `*_source` value names. */
export const SOURCE_PAGES: Partial<Record<string, CreditPage>> = {
	'gaia-dr4': 'gaia',
	'gaia-dr4-flame': 'gaia',
	'gaia-dr4-flame-spec': 'gaia',
	'gaia-dr4-gspphot': 'gaia',
	'gaia-dr4-orbits': 'gaia',
	jmdc: 'jmdc',
	'hipparcos-2007': 'hipparcos',
	'hipparcos-1997': 'hipparcosPhotometry',
	simbad: 'simbad',
	'simbad-hip': 'simbad',
	'simbad-parallax': 'simbad',
	'reyle-2021': 'reyle',
	ultracoolsheet: 'ultracoolsheet',
	'hunt-reffert-2024': 'huntReffert',
	'atnf-psrcat': 'atnf',
	'mcgill-magnetars': 'mcgill',
	'fast-gpps': 'gpps',
	'gentile-fusillo-2021': 'gentileFusillo',
	'obrien-2024': 'obrien',
	'desi-dr1-white-dwarfs': 'desiWhiteDwarfs',
	'vincent-2024': 'vincent',
	'fortin-lmxb': 'fortinLmxb',
	'fortin-hmxb': 'fortinHmxb',
	watchdog: 'watchdog',
	blackcat: 'blackcat',
	'walton-2022-ulx': 'walton',
	'xrb-papers': 'literature',
	'van-den-bosch-2016': 'vanDenBosch',
	'agn-black-hole-mass-database': 'agnMass',
	'bica-2008-nebulae': 'bica2008',
	'bica-2020-nebulae': 'bica2020',
	'nasa-exoplanet-archive': 'nasaExoplanetArchive',
	'exoplanet-eu': 'exoplanetEu',
	'open-exoplanet-catalogue': 'openExoplanetCatalogue',
	'iau-nameexoworlds': 'nameExoWorlds'
};

/** The credit of each source that a galaxy, a cluster or a group table names. */
export const GALAXY_SOURCE_PAGES: Partial<Record<string, CreditPage>> = {
	lvdb: 'lvdb',
	'lvdb-clusters': 'lvdb',
	lvg: 'lvg',
	hecate: 'hecate',
	'cosmicflows-4': 'cosmicflows',
	'cosmicflows-4-groups': 'cosmicflows',
	'ned-lvs': 'nedLvs',
	'desi-dr1': 'desi',
	'sdss-dr17': 'sdss',
	allwise: 'allwise',
	'sga-2020': 'sga',
	'salo-2015': 'salo',
	'de-blok-2008': 'deBlok',
	'oh-2015': 'littleThings',
	'iye-2019': 'iye',
	'buta-2015': 'buta',
	'herrera-endoqui-2015': 'herreraEndoqui',
	'nair-abraham-2010': 'nairAbraham',
	'openngc-galaxies': 'openngc',
	'galaxy-zoo-desi': 'galaxyZoo',
	'pustilnik-2019': 'pustilnik',
	desivast: 'desivast',
	'bass-dr2': 'bass',
	'3crr': 'threeCrr',
	'fermi-4lac-dr3': 'fermi4lac',
	'roma-bzcat-5': 'bzcat',
	'kourkchi-tully-2017': 'kourkchiTully',
	'kourkchi-tully-2017-associations': 'kourkchiTully',
	'tully-2015': 'tully',
	'tempel-2017': 'tempel',
	'abell-aco': 'abell',
	'mscc-clusters': 'mscc',
	mscc: 'mscc',
	sscc: 'mscc',
	'mcxc-ii': 'mcxc',
	'planck-psz2': 'psz2',
	'erass1-clusters': 'erass1',
	'einasto-2001': 'einasto',
	baumgardt: 'baumgardt',
	'baumgardt-local-group': 'baumgardt',
	harris: 'harris',
	'hunt-reffert-clusters': 'huntReffert',
	mocadb: 'mocadb',
	ucc: 'ucc',
	quintana: 'quintana',
	wright: 'wright',
	'bica-2008': 'bica2008',
	'bica-2020': 'bica2020',
	'bologna-rbc': 'bologna',
	huxor: 'huxor'
};

/** The credits of the census keys of `/about/data` that are no `*_source`
 *  value. `star-systems` is assembled from several catalogues, so it credits
 *  none of them alone. */
export const CENSUS_PAGES: Partial<Record<string, CreditPage[]>> = {
	'gaia-dr4-nss': ['gaia'],
	'pastel-2020': ['pastel'],
	'apogee-dr17': ['apogee'],
	'lamost-dr10': ['lamost', 'lamostMStars'],
	'gcvs-5.1': ['gcvs'],
	spicy: ['spicy'],
	'apokasc-3': ['apokasc3'],
	'xiang-rix-2022': ['xiangRix'],
	'david-hillenbrand-2015': ['davidHillenbrand'],
	'mamajek-hillenbrand-2008': ['mamajekHillenbrand'],
	'stock-2018': ['stock'],
	'casagrande-2011': ['casagrande2011'],
	xhip: ['xhip'],
	openngc: ['openngc'],
	'iau-wgsn': ['starNames']
};

/** The export's credits behind a census key of `/about/data`. */
export function censusCredits(
	key: string,
	credits: readonly ExtrasolarCredit[]
): ExtrasolarCredit[] {
	const keyed = credits.filter((credit) => credit.key === key);
	if (keyed.length > 0) return keyed;
	const pages = CENSUS_PAGES[key] ?? [SOURCE_PAGES[key] ?? GALAXY_SOURCE_PAGES[key]];
	return pages.flatMap((page) => (page && findCredit(credits, CREDIT_PAGES[page])) || []);
}

/** Distances from a redshift through the 2M++ flow model. */
const FLOW_METHODS = new Set(['redshift', 'group-redshift']);

/** The credits of the catalogues that the `*_source` columns of a galaxy's,
 *  a cluster's or a group's home row name, and Walton et al. where the page
 *  lists ULX candidates (`listsUlx`), then those of the mass of the galaxy's
 *  central black hole, from its row `hole`, then the papers of `works`: the
 *  values of the galaxy list. */
export function galaxyCredits(
	record: ExtrasolarRecord,
	works: readonly ValueReference[],
	hole: TableRow | null = null,
	listsUlx = false
): StarCredit[] {
	const pages = new Set<CreditPage | undefined>();
	if (listsUlx) pages.add('walton');
	const home = homeRow(record);
	for (const name of home?.container.names() ?? []) {
		if (name.endsWith('_source')) pages.add(GALAXY_SOURCE_PAGES[home!.text(name) ?? '']);
	}
	const methods = [home?.text('distance_method'), home?.text('adopted_method')];
	if (methods.some((method) => FLOW_METHODS.has(method ?? ''))) pages.add('flow');
	const depth = home && cloudDepth(home, 'adopted_method');
	for (const work of depth ? surfaceWorks(depth) : []) pages.add(work);
	return [
		...creditsOf(pages, record.credits),
		...holeMassCredits(hole, record.credits),
		...paperCredits(unique(works))
	];
}

/** The export's credits of the works of `depth`. */
export function surfaceCredits(
	depth: CloudDepth | null,
	credits: readonly ExtrasolarCredit[]
): StarCredit[] {
	return depth ? creditsOf(new Set(surfaceWorks(depth)), credits) : [];
}

/** Only the geometry selected for this sightline contributes. */
export function depthCredits(record: ExtrasolarRecord): StarCredit[] {
	const row = homeRow(record);
	if (row?.text('adopted_method') !== 'disc') return [];
	const sources = new Set(
		['depth_pa', 'depth_tilt', 'depth_side', 'depth_rings'].map((key) => row.text(key))
	);
	const result: StarCredit[] = [];
	for (const source of sources) {
		if (!source) continue;
		if (
			source === row.text('depth_side') &&
			(source === 'galaxy-literature' || source === 'galaxy-literature-claims')
		) {
			result.push({
				key: 'iye-2024',
				label: m.source_iye_2024_name(),
				url: 'https://doi.org/10.1093/pasj/psae064'
			});
			continue;
		}
		const matches = creditsOf(new Set([GALAXY_SOURCE_PAGES[source]]), record.credits);
		if (matches.length) result.push(...matches);
		else result.push({ key: source, label: starSourceName(source) });
	}
	return result;
}

/** The credits of the distance of a galaxy, which a member at the galaxy's
 *  distance takes, by its `adopted_method`: the catalogue of its measurement,
 *  of its group's measurement, or of the galaxy's or its group's redshift with
 *  the flow model, or the works of a distance of the galaxy list. */
export function hostDistanceCredits(host: HostDistance | null): StarCredit[] {
	const home = host && homeRow(host.galaxy);
	if (!home) return [];
	const group = host.group && homeRow(host.group);
	const method = home.text('adopted_method');
	const pages = new Set<CreditPage | undefined>();
	const catalogue = (row: TableRow | null, column: string) =>
		pages.add(GALAXY_SOURCE_PAGES[row?.text(column) ?? '']);
	if (method === 'redshift') catalogue(home, 'redshift_source').add('flow');
	else if (method === 'group-redshift') catalogue(group, 'redshift_source').add('flow');
	else if (method === 'group') catalogue(group, 'group_distance_source');
	else if (method !== null && method === home.text('measured_distance_method')) {
		catalogue(home, 'measured_distance_source');
	} else if (method !== null && method === home.text('distance_method')) {
		return paperCredits(host.works);
	}
	return creditsOf(pages, host.galaxy.credits);
}

/** Modelled depths also depend on the host distance. */
export function showsHostDistance(record: ExtrasolarRecord, nodes: readonly SystemNode[]): boolean {
	if (record.home === ULX_SLUG || record.home === BLACK_HOLE_MASS_SLUG) return true;
	const beyondClouds = (method: string | null, pc: number | null) =>
		method === GALAXY_METHOD && pc !== null && cloudAt(pc) === undefined;
	const home = homeRow(record);
	const method = home?.text('adopted_method');
	if (method === 'disc' || method === 'halo') return true;
	const distance = home && starDistance(home, astrometricOrbit(record));
	const group = distance?.from === 'group' ? distance.pc : null;
	return (
		beyondClouds(home?.text('distance_method') ?? null, group) ||
		nodes.some((node) => beyondClouds(node.distanceMethod, node.distance))
	);
}

/** The credits of the mass on a Black-hole mass row: the catalogue of
 *  `mass_source`, then the works of `mass_reference`. */
function holeMassCredits(
	hole: TableRow | null | undefined,
	credits: readonly ExtrasolarCredit[]
): StarCredit[] {
	if (!hole) return [];
	return [
		...creditsOf(new Set([SOURCE_PAGES[hole.text('mass_source') ?? '']]), credits),
		...citationCredits(citations(hole, 'mass_reference'))
	];
}

/** The credits of what a System row names as its source. */
const SYSTEM_PAGES: Partial<Record<string, CreditPage[]>> = {
	msc: ['msc'],
	wds: ['wds'],
	orb6: ['orb6'],
	sbx: ['sbx'],
	'el-badry-2021': ['elBadry'],
	simbad: ['simbad'],
	'simbad-type': ['simbad'],
	'gaia-dr4-orbits': ['gaia'],
	'atnf-psrcat': ['atnf'],
	'fortin-lmxb': ['fortinLmxb'],
	'fortin-hmxb': ['fortinHmxb'],
	watchdog: ['watchdog'],
	blackcat: ['blackcat'],
	'xrb-papers': ['literature'],
	'nasa-exoplanet-archive': ['nasaExoplanetArchive'],
	'exoplanet-eu': ['exoplanetEu'],
	'open-exoplanet-catalogue': ['openExoplanetCatalogue'],
	'planet-catalogues': ['nasaExoplanetArchive', 'exoplanetEu', 'openExoplanetCatalogue']
};

/** The sources a System row names. */
function systemSources({ sources, members, orbit, star }: SystemNode): (string | null)[] {
	return [
		...sources,
		...members.map((member) => member.source),
		orbit?.massRatioSource ?? null,
		orbit?.periodSource ?? null,
		orbit?.semiMajorAxisSource ?? null,
		orbit?.eccentricitySource ?? null,
		orbit?.inclinationSource ?? null,
		orbit?.nodeSource ?? null,
		orbit?.argPeriastronSource ?? null,
		orbit?.epochSource ?? null,
		star?.massSource ?? null,
		star?.teffSource ?? null,
		star?.loggSource ?? null,
		star?.metallicitySource ?? null,
		star?.ageSource ?? null,
		star?.spectralTypeSource ?? null
	];
}

/** The classes that the panel shows from a catalogue of their own, whose
 *  source gets a credit. */
const CREDITED_CLASSES = new Set(['white dwarf', 'X-ray binary']);

/** The source columns of the Pulsar timing values that a panel shows. */
const TIMING_SOURCES = ['timing_source', 'spin_source', 'dispersion_source', 'binary_source'];
/** The source columns of the White-dwarf fit values that the panel of one
 *  star shows. */
const WHITE_DWARF_SOURCES = ['fit_source', 'spectral_class_source'];

/** The source columns of a planet host's values on its Point source row, each
 *  from the first catalogue that has it. The radius is credited by its
 *  Metadata source. */
const HOST_VALUE_SOURCES = [
	'host_teff_source',
	'host_mass_source',
	'host_metallicity_source',
	'host_logg_source',
	'host_age_source'
];

/** The `distance_method` of a member of a galaxy at the galaxy's distance. */
const GALAXY_METHOD = 'galaxy';
/** The catalogue of the Clouds' distances. */
const CLOUD_CATALOGUE = 'magellanic-clouds';

/** The credit of the distance a panel shows from `row`, where it is from a
 *  catalogue. A Cloud's distance takes the paper of its Cloud, whichever
 *  catalogue carries it. */
function distancePage(distance: StarDistance | null, row: TableRow | null): CreditPage | undefined {
	if (!distance?.source) return undefined;
	const cloud =
		distance.from === 'group' && row?.text('distance_method') === GALAXY_METHOD
			? cloudAt(distance.pc)
			: undefined;
	return cloud ?? SOURCE_PAGES[distance.source];
}

/** The root among `nodes` whose distance `record` shows: a star that takes it
 *  has the source `star-systems`, and a node or a held star has it on its
 *  System row. */
function sharingRoot(
	record: ExtrasolarRecord,
	distance: StarDistance | null,
	nodes: readonly SystemNode[]
): SystemNode | undefined {
	if (distance?.source !== STAR_SYSTEMS && record.home !== SYSTEM_SLUG) return undefined;
	const root = systemRoot(record);
	return nodes.find(({ id }) => id === root);
}

/** The credits of the catalogues that give a root its distance. A Cloud's is
 *  its paper, with the surveys of the surface that places the system. */
function rootDistancePages(root: SystemNode): (CreditPage | undefined)[] {
	const { distance, distanceMethod, distanceSources } = root;
	const depth = systemDepth(distanceMethod, distance);
	if (depth) return surfaceWorks(depth);
	return distanceSources.map((source) =>
		source === CLOUD_CATALOGUE && distance !== null ? cloudAt(distance) : SOURCE_PAGES[source]
	);
}

/** The paper of an X-ray binary's distance, where the panel of `record` shows
 *  it: the distance group of its point, or the distance of its root. A Cloud's
 *  distance has the credit of its Cloud. */
function xRayDistanceCitations(
	record: ExtrasolarRecord,
	home: TableRow | null,
	distance: StarDistance | null
): SystemCitation[] {
	const binary = record.rows.get(X_RAY_BINARY_SLUG);
	if (!binary) return [];
	const shown =
		record.home === SYSTEM_SLUG
			? home?.number('distance') != null
			: distance?.from === 'group' && X_RAY_BINARY_SOURCES.has(distance.source ?? '');
	if (!shown) return [];
	return citations(binary, 'distance_reference').filter(({ source }) => source !== CLOUD_CATALOGUE);
}

export interface StarCredit {
	key: string;
	label: string;
	url?: string;
	note?: string;
}

/** The works of `citations`, each once, by its first citation with a title. A
 *  work with no title shows its key. */
export function citationCredits(citations: readonly SystemCitation[]): StarCredit[] {
	const works = new Map<string, StarCredit>();
	const titled = new Set<string>();
	for (const { reference, short, title, url } of citations) {
		const label = title ?? reference;
		if (label === null) continue;
		const key = url ?? label;
		if (titled.has(key) || (title === null && works.has(key))) continue;
		if (title !== null) titled.add(key);
		works.set(key, { key, label, url: url ?? undefined, note: short ?? undefined });
	}
	return [...works.values()];
}

/** The credits of the catalogues that gave this record its values and `nodes`,
 *  the System rows its panel shows, then the papers that `references` cites
 *  for its values from the literature table. `measured` is the point whose
 *  paper gives a held star its radius. The root among `nodes` credits the
 *  record's distance where that is its system's. */
export function starCredits(
	record: ExtrasolarRecord,
	references?: GlobalObjectData['references'],
	nodes: readonly SystemNode[] = [],
	measured: SystemNode | null = null
): StarCredit[] {
	const pages = new Set<CreditPage | undefined>();
	const { nameSource: name, radius, class: cls, classSource } = record.metadata;
	pages.add(SOURCE_PAGES[radius?.source ?? '']);
	if (CREDITED_CLASSES.has(cls ?? '')) pages.add(SOURCE_PAGES[classSource ?? '']);
	const home = homeRow(record);
	const distance = home && starDistance(home, astrometricOrbit(record));
	pages.add(distancePage(distance, home));
	const depth = distance?.from === 'group' && home ? cloudDepth(home) : null;
	for (const work of depth ? surfaceWorks(depth) : []) pages.add(work);
	// A timing distance comes from the Pulsar timing row, from the group that
	// Point source reads from that row, or from the node of a held star.
	const node = record.home === SYSTEM_SLUG ? home?.number('parent') : undefined;
	const held = nodes.find(({ id }) => id === node);
	if (
		(distance?.from === 'group' && home?.text('distance_method') === 'ymw16') ||
		held?.distanceMethod === 'ymw16'
	) {
		pages.add('ymw16');
	}
	// A node at its Cloud's distance, as the root of a binary that no point holds.
	for (const { distanceMethod, distance: pc } of nodes) {
		if (distanceMethod === GALAXY_METHOD && pc !== null) pages.add(cloudAt(pc));
	}
	const shared = sharingRoot(record, distance, nodes);
	for (const page of shared ? rootDistancePages(shared) : []) pages.add(page);
	if (name === 'iau-wgsn') pages.add('starNames');
	// A Hipparcos name is a designation from XHIP.
	else if (name === 'hipparcos-2007') pages.add('xhip');
	else if (name) pages.add(SOURCE_PAGES[name]);
	for (const source of nodes.flatMap(systemSources)) {
		for (const page of SYSTEM_PAGES[source ?? ''] ?? []) pages.add(page);
	}
	// A node shows no one-star values: no metallicity, no host values.
	const oneStar = !record.rows.has(SYSTEM_SLUG);
	for (const row of record.rows.values()) {
		pages.add(SOURCE_PAGES[row.text('astrometry_source') ?? '']);
		pages.add(SOURCE_PAGES[row.text('host_star_source') ?? '']);
		if (oneStar) {
			for (const column of [...HOST_VALUE_SOURCES, ...WHITE_DWARF_SOURCES]) {
				pages.add(SOURCE_PAGES[row.text(column) ?? '']);
			}
		}
		if (
			row.text('gaia_photometry_source') ||
			row.text('gspphot_source') ||
			row.text('gspspec_source')
		)
			pages.add('gaia');
		if (row.text('orbit_source')) pages.add('gaia');
		// PASTEL and the GCVS join by SIMBAD ids, LAMOST by its M-star catalogue.
		if (row.text('pastel_source')) pages.add('pastel').add('simbad');
		if (row.text('apogee_source')) pages.add('apogee');
		if (row.text('lamost_source')) pages.add('lamost').add('lamostMStars');
		if (row.text('gcvs_source')) pages.add('gcvs').add('simbad');
		if (row.text('spicy_source')) pages.add('spicy');
		for (const column of TIMING_SOURCES) pages.add(SOURCE_PAGES[row.text(column) ?? '']);
		pages.add(SOURCE_PAGES[row.text('ulx_source') ?? '']);
		if (oneStar && row.text('xhip_metallicity_source')) pages.add('xhip');
	}
	if (home && hipparcosType(record.metadata.spectralType, home)) pages.add('hipparcosPhotometry');
	const cited: Cited = { pages, papers: [], references };
	if (home) addSurfaceCredits(home, distance, cited);
	// A paper's age is shown before a catalogue's.
	const dated = home && !literatureAge(home) ? catalogueAge(home) : null;
	if (dated) pages.add(AGE_PAGES[dated.catalogue]);
	const mass = starMass(home);
	return [
		...creditsOf(pages, record.credits),
		...citationCredits(xRayDistanceCitations(record, home, distance)),
		...holeMassCredits(record.rows.get(BLACK_HOLE_MASS_SLUG), record.credits),
		...paperCredits(
			unique([
				...(distance?.source === LITERATURE ? (references?.distance ?? []) : []),
				...(shared?.distancePapers ?? []),
				...(radius?.source === LITERATURE ? (references?.paper_radius ?? []) : []),
				...(radius?.source === RELATION ? (references?.relation_radius ?? []) : []),
				...(oneStar && mass?.source === 'mass_literature' ? (references?.paper_mass ?? []) : []),
				...(oneStar && mass?.source === 'mass_relation' ? (references?.relation_mass ?? []) : []),
				...(home && literatureAge(home) ? (references?.paper_age ?? []) : []),
				...(home?.text('paper_mag_source') === LITERATURE ? (references?.paper_mag ?? []) : []),
				...cited.papers,
				...(measured?.radiusPapers ?? [])
			])
		)
	];
}

/** The credit of each age catalogue. */
const AGE_PAGES: Record<AgeCatalogue, CreditPage> = {
	apokasc3: 'apokasc3',
	xiang_rix: 'xiangRix',
	mamajek_hillenbrand: 'mamajekHillenbrand',
	stock: 'stock',
	casagrande: 'casagrande2011',
	david_hillenbrand: 'davidHillenbrand'
};

/** Whether the spectral type `shown` is the Hipparcos one. The families read
 *  SIMBAD's type, then the type of its system, then Hipparcos's. */
function hipparcosType(shown: string | null, row: TableRow): boolean {
	return (
		shown !== null &&
		row.text('simbad_sp_type') === null &&
		row.text('simbad_system_sp_type') !== shown &&
		row.text('sp_type') === shown
	);
}

/** The papers of `papers`, each once, by their link. */
function unique(papers: readonly ValueReference[]): ValueReference[] {
	return [...new Map(papers.map((paper) => [paper.url, paper])).values()];
}

/** The credits of a panel's values, and the papers that `references` cites. */
interface Cited {
	pages: Set<CreditPage | undefined>;
	papers: ValueReference[];
	references: GlobalObjectData['references'];
}

/** The credits of the V magnitude that `apparent_v_source` names. */
const V_PAGES: Partial<Record<string, CreditPage[]>> = {
	'hipparcos-2007': ['hipparcosPhotometry'],
	'hipparcos-1997': ['hipparcosPhotometry'],
	simbad: ['simbad'],
	// Converted from Gaia's G and BP − RP.
	'riello-2021': ['gaia', 'riello']
};

/** The credits of the surface values of a Point source row: its Teff, log g,
 *  luminosity and V magnitudes. The absolute V takes the distance and the
 *  extinction of its V. */
function addSurfaceCredits(row: TableRow, distance: StarDistance | null, cited: Cited): void {
	if (row.number('teff') !== null) addInput('teff', row.text('teff_source'), row, distance, cited);
	if (row.number('logg') !== null) addInput('logg', row.text('logg_source'), row, distance, cited);
	if (row.number('luminosity') !== null) {
		addInput('luminosity', row.text('luminosity_source'), row, distance, cited);
	}
	const vSource = row.text('apparent_v_source');
	if (row.number('apparent_v') !== null && vSource) {
		for (const page of V_PAGES[vSource] ?? [SOURCE_PAGES[vSource]]) cited.pages.add(page);
	}
	if (row.number('absolute_v') !== null) addReddening(row, cited.pages);
}

/** The papers that a panel cites, as its sources list them. */
export function paperCredits(papers: readonly ValueReference[]): StarCredit[] {
	return papers.map((paper) => ({
		key: paper.url,
		label: paper.title,
		url: paper.url,
		note: paper.short
	}));
}

/** The credits of the inputs of an interior fit, by their source in the row. */
const FIT_INPUT_PAGES: Partial<Record<string, CreditPage[]>> = {
	'gaia-dr4-gspphot': ['gaia'],
	'gaia-dr4-gspspec': ['gaia'],
	'gaia-dr4-esphs': ['gaia'],
	'gaia-dr4-flame': ['gaia'],
	'gaia-dr4-flame-spec': ['gaia'],
	'apogee-dr17': ['apogee'],
	'lamost-dr10': ['lamost', 'lamostMStars'],
	'pastel-2020': ['pastel', 'simbad'],
	xhip: ['xhip'],
	'casagrande-2010': ['casagrande'],
	// Torres 2010 corrects the coefficients of Flower's relations.
	'flower-1996': ['flower', 'torres'],
	'bolometric-correction': ['flower', 'torres']
};

/** B − V and V are Hipparcos's, else SIMBAD's. */
function photometryPage(row: TableRow, hipparcos: string): CreditPage {
	return row.number(hipparcos) !== null ? 'hipparcosPhotometry' : 'simbad';
}

/** GSP-Phot's A0, where the export takes it for the star's V. */
function addReddening(row: TableRow, pages: Set<CreditPage | undefined>): void {
	if (row.text('extinction_source') === 'gaia-dr4-gspphot') pages.add('gaia');
}

/** What gave a fit's distance: a catalogue, a paper, or the parallax of the
 *  star's astrometry or of its orbit solution. */
function addDistance(row: TableRow, distance: StarDistance | null, cited: Cited): void {
	if (distance?.source === LITERATURE) cited.papers.push(...(cited.references?.distance ?? []));
	else if (distance?.parallax?.fromOrbit) cited.pages.add('gaia');
	else if (distance?.parallax) cited.pages.add(SOURCE_PAGES[row.text('astrometry_source') ?? '']);
	else cited.pages.add(distancePage(distance, row));
}

/** The credits of the source of a Teff, a log g or a luminosity. A Teff from
 *  B − V and a luminosity from V or from a measured radius rest on the
 *  photometry, distance and radius of the row; a luminosity from a mass and a
 *  log g on the paper of each. */
function addInput(
	quantity: 'teff' | 'logg' | 'luminosity',
	source: string | null,
	row: TableRow,
	distance: StarDistance | null,
	cited: Cited
): void {
	const { pages, papers, references } = cited;
	for (const page of FIT_INPUT_PAGES[source ?? ''] ?? []) pages.add(page);
	if (source === 'host-star') pages.add(SOURCE_PAGES[row.text(`host_${quantity}_source`) ?? '']);
	if (source === LITERATURE) papers.push(...(references?.[`paper_${quantity}`] ?? []));
	if (source === RELATION) papers.push(...(references?.[`relation_${quantity}`] ?? []));
	if (source === 'casagrande-2010' || source === 'flower-1996') {
		pages.add(photometryPage(row, 'b_v'));
		addReddening(row, pages);
	}
	if (source === 'bolometric-correction') {
		pages.add(photometryPage(row, 'v_mag'));
		addDistance(row, distance, cited);
		addReddening(row, pages);
	}
	if (source === 'mass-gravity') {
		papers.push(...(references?.paper_mass ?? []), ...(references?.paper_logg ?? []));
	}
	if (source === 'radius') {
		if ((row.number('radius_literature') ?? 0) > 0) {
			papers.push(...(references?.paper_radius ?? []));
		} else {
			// The diameter's distance: a paper's, else the star's own parallax.
			pages.add('jmdc');
			if (row.text('distance_source') === LITERATURE) {
				papers.push(...(references?.distance ?? []));
			} else pages.add(SOURCE_PAGES[row.text('astrometry_source') ?? '']);
		}
	}
}

/** The credits of a star's interior: the papers of a curated block, or the
 *  stellar models of a fit, then the catalogues, relations and papers of its
 *  inputs. */
export function starInteriorCredits(
	interior: StarInterior,
	record: ExtrasolarRecord,
	references?: GlobalObjectData['references']
): StarCredit[] {
	if (interior.tier === CURATED_TIER) {
		return (interior.curated?.sources ?? []).map((work) => ({
			key: work.url,
			label: work.title,
			url: work.url,
			note: work.note
		}));
	}
	const cited: Cited = { pages: new Set(), papers: [], references };
	for (const page of FIT_INPUT_PAGES[interior.fehSource ?? ''] ?? []) cited.pages.add(page);
	const home = homeRow(record);
	if (home) {
		const distance = starDistance(home, astrometricOrbit(record));
		addInput('teff', interior.teffSource, home, distance, cited);
		addInput('luminosity', interior.luminositySource, home, distance, cited);
	}
	return [
		...creditsOf(new Set(['mist']), record.credits),
		...creditsOf(cited.pages, record.credits),
		...paperCredits(unique(cited.papers))
	];
}

/** The credits of the catalogues that gave a planet its name and values. A
 *  sky solution from Gaia credits Gaia. */
export function planetCredits(planet: Planet, credits: readonly ExtrasolarCredit[]): StarCredit[] {
	const pages = new Set([SOURCE_PAGES[planet.name_source ?? '']]);
	for (const source of Object.values(planet.sources)) pages.add(SOURCE_PAGES[source]);
	return creditsOf(pages, credits);
}

/** The credits of the three planet catalogues, for a page about every planet. */
export function planetCatalogueCredits(credits: readonly ExtrasolarCredit[]): StarCredit[] {
	return creditsOf(
		new Set<CreditPage>(['nasaExoplanetArchive', 'exoplanetEu', 'openExoplanetCatalogue']),
		credits
	);
}

/** The export's credits of the catalogues that `sources` name, each once: a
 *  nebula catalogue by the key of its credit, then any other `*_source` value
 *  by its page. */
export function sourceCredits(
	sources: readonly (string | null)[],
	credits: readonly ExtrasolarCredit[]
): StarCredit[] {
	const keyed = credits.filter((credit) => credit.key && sources.includes(credit.key));
	return [
		...keyed.map(starCredit),
		...creditsOf(new Set(sources.map((source) => SOURCE_PAGES[source ?? ''])), credits)
	];
}

/** The export's credits of these pages, in the order of CREDIT_PAGES. */
function creditsOf(
	pages: ReadonlySet<CreditPage | undefined>,
	credits: readonly ExtrasolarCredit[]
): StarCredit[] {
	const out: StarCredit[] = [];
	for (const page of Object.keys(CREDIT_PAGES) as CreditPage[]) {
		if (!pages.has(page)) continue;
		const credit = findCredit(credits, CREDIT_PAGES[page]);
		if (credit) out.push(starCredit(credit));
	}
	return out;
}

/** A credit of the export in the reader's language. The credit of the
 *  literature table is a phrase, not a catalogue name. */
export function localizedStarCredit(credit: ExtrasolarCredit): ExtrasolarCredit {
	if (!credit.source.includes(CREDIT_PAGES.literature)) return credit;
	return {
		...credit,
		name: m.star_credit_literature_name(),
		organisation: m.star_credit_literature_note()
	};
}

function findCredit(
	credits: readonly ExtrasolarCredit[],
	page: string
): ExtrasolarCredit | undefined {
	return credits.find((credit) => credit.source.includes(page));
}

export function starCredit(credit: ExtrasolarCredit): StarCredit {
	const note = credit.license ? `${credit.organisation} · ${credit.license}` : credit.organisation;
	return { key: credit.source, label: credit.name, url: credit.source, note };
}

/** The sections of the references that list the papers of the extrasolar
 *  catalogues, each with the credits it takes. */
const CATALOGUE_SECTIONS: Partial<Record<ReferenceSection, (credit: ExtrasolarCredit) => boolean>> =
	{ star_references: isStarCredit, galaxy_references: isGalaxyCredit };

/** The papers of the extrasolar catalogues that a section of /credits lists.
 *  The credit of the literature table cites nothing itself: its papers have
 *  their rows. */
function catalogueReferences(
	credits: readonly ExtrasolarCredit[],
	section: ReferenceSection
): Reference[] {
	const listed = CATALOGUE_SECTIONS[section];
	if (!listed) return [];
	return credits
		.filter((credit) => credit.kind === 'paper' && listed(credit))
		.flatMap((credit) =>
			credit.citation
				? [
						{
							title: credit.citation,
							url: credit.source,
							contribution: credit.name,
							license: credit.license,
							attribution: credit.attribution
						}
					]
				: []
		);
}

/** The rows of a section of the references. The star and galaxy sections
 *  lead with the papers of their catalogues (`stars`: the credits of the
 *  extrasolar export). */
export function referenceRows(
	credits: Credits,
	section: ReferenceSection,
	stars: readonly ExtrasolarCredit[]
): Reference[] {
	const rows = credits[section] ?? [];
	const papers = catalogueReferences(stars, section);
	const listed = new Set(papers.map((ref) => ref.url));
	return [...papers, ...rows.filter((ref) => !listed.has(ref.url))];
}

/** The number of distinct works that /credits lists as references. */
export function referenceCount(credits: Credits, stars: readonly ExtrasolarCredit[]): number {
	const rows = REFERENCE_SECTIONS.flatMap(({ key }) => referenceRows(credits, key, stars));
	return new Set(rows.map((ref) => ref.url)).size;
}

/** The works that only the Interior table rests on. */
const INTERIOR_PAGES: readonly string[] = [CREDIT_PAGES.mist];

/** The credits of the star catalogues for /credits; none where the host
 *  serves no extrasolar export, or may show none of it. */
export async function fetchStarCatalogueCredits(): Promise<ExtrasolarCredit[]> {
	const meta = await fetchExtrasolarMetadata().catch((e: unknown) => {
		console.warn('[credits] extrasolar metadata did not load:', e);
		return null;
	});
	return shownStarCredits(meta);
}

/** The catalogues that a compare row credits in its bar: the star catalogues
 *  when it draws an object of the extrasolar catalogue. Such an object is a
 *  star: the row draws no galaxy, star cluster or group, which have no radius. */
export function compareCatalogueCredits(
	meta: ExtrasolarMetadata | null,
	objectIds: readonly string[]
): ExtrasolarCredit[] {
	if (!objectIds.some(isStarObjectId)) return [];
	return shownStarCredits(meta).filter(inSceneCredits).filter(isStarCredit);
}

/** The credits of `meta` that the host may show. The works of the Interior
 *  table count only where the host may show that table. */
export function shownStarCredits(meta: ExtrasolarMetadata | null): ExtrasolarCredit[] {
	if (!meta || !Object.values(meta.tables).some((table) => extrasolarAllowed(table))) return [];
	const interior = meta.tables[INTERIOR_SLUG];
	const interiorShown = interior !== undefined && extrasolarAllowed(interior);
	return meta.credits
		.filter((c) => !isWikidataCredit(c))
		.filter((c) => interiorShown || !INTERIOR_PAGES.some((page) => c.source.includes(page)))
		.map(localizedStarCredit);
}
