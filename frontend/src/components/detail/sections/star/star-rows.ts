/** A star's most useful values, grouped by meaning. */

import * as m from '#lib/paraglide/messages.js';
import type { CrossId } from '#lib/fetch/extrasolar/container.ts';
import {
	astrometricOrbit,
	distanceParallax,
	LITERATURE,
	STAR_SYSTEMS,
	starDistance,
	type ExtrasolarRecord,
	type StarDistance,
	POINT_SOURCE_SLUG,
	PULSAR_TIMING_SLUG,
	type StarRadius,
	type StarRadiusSource,
	type TableRow,
	ULX_SLUG,
	X_RAY_BINARY_SLUG,
	X_RAY_BINARY_SOURCES
} from '#lib/fetch/extrasolar/lookup.ts';
import { PC_AU } from '#lib/scene/starfield/tree.ts';
import {
	catalogueAge,
	flameLowMass,
	flameRuns,
	isCompact,
	literatureAge,
	starMass,
	starTeff,
	type FlameRun
} from '#lib/scene/starfield/record.ts';
import {
	boundErrors,
	formatDeclination,
	formatRightAscension,
	plusMinus,
	withBounds,
	withError
} from '#lib/format/star.ts';
import {
	formatCatalogueQuantity,
	formatMeasuredQuantity,
	formatUnit,
	formatValueSpan,
	fractionDigits,
	joinParts,
	powerOfTen,
	sigFigures
} from '#lib/format/quantities.ts';
import { printedAge } from '#lib/format/age.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import {
	formatKelvin,
	formatKelvinRange,
	formatTemperature,
	formatTemperatureRange
} from '#lib/format/temperature.ts';
import { SOLAR_MASS_KG } from '#lib/format/mass.ts';
import { SOLAR_LUMINOSITY_W } from '#lib/format/light.ts';
import {
	ageReading,
	densityReading,
	diameterReading,
	gravityReading,
	luminosityReading,
	massReading,
	starTemperatureReading,
	type Reading
} from '#lib/format/readings.ts';
import { metallicityComparison } from '#lib/format/metallicity.ts';
import { SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { G0_M_S2 } from '#lib/math/travel/constants.ts';
import { ROUGH_TIER } from '#lib/fetch/extrasolar/interior.ts';
import {
	WARP_WORKS,
	cloudDepth,
	modelWorks,
	type CloudDepth,
	type SurfaceWork
} from '#lib/fetch/extrasolar/magellanic.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { chooseMetallicity, type MetallicityQuantity } from './metallicity';
import {
	ULX_DESIGNATIONS,
	centralHoleRow,
	centralHoleSections,
	centralHoleStats,
	neutronStarSections,
	neutronStarStats,
	pulsarRows,
	ulxCandidateRow,
	ulxSections,
	ulxStats,
	whiteDwarfRows,
	withUlxSections
} from './compact-rows';
import type { EntityRef, InteriorBlock, Temperatures } from '#lib/fetch/objects/object-data.ts';
import type { SystemNode } from '#lib/fetch/extrasolar/systems.ts';
import { neutronStar } from '#lib/scene/black-hole/compact.ts';
import type { StarStructure } from '../../state/star-interior.svelte';

/** Light years in one parsec. */
export const PC_LY = PC_AU / 63_241.077;

export interface StarRowEntry {
	label: string;
	value: string;
	/** Where the value leads, off the site. */
	href?: string;
	/** What this particular value is. */
	tooltip?: string;
	/** What the quantity is, on the label. */
	definition?: string;
	/** A word on how the value was had: assumed, computed. */
	note?: string;
	/** The colour class of a dot before the value that grades it. */
	dot?: string;
	/** Objects, linked, in place of the value. */
	entities?: EntityRef[];
	/** The label is a catalogue's name, kept as written: "eRASS1". */
	labelIsName?: true;
}

export interface StarSection {
	key: string;
	title: string;
	rows: StarRowEntry[];
	/** The photosphere, as a temperature scale under the rows. */
	temperature?: StarTemperature;
	/** The section links to the Structure tab. */
	structure?: true;
	/** Prose under the rows, each list under its label: too long for a value. */
	notes?: { label: string; items: readonly string[] }[];
}

interface Catalogue {
	label: () => string;
	/** Written before the id in the row, as the literature writes it. */
	designation?: string;
	/** SIMBAD's name of the id: the text written before it, or a function where SIMBAD
	 *  knows only some ids (null for the others). Absent where SIMBAD knows no id. */
	simbad?: string | ((id: string) => string | null);
	/** The object's page in the catalogue's own service, found by the id. */
	page?: Page;
}

interface Page {
	label: () => string;
	href: (id: string) => string;
}

/** NED-LVS names a galaxy by NED's preferred name. */
const NED: Page = {
	label: m.source_ned_name,
	href: (id) => `https://ned.ipac.caltech.edu/byname?objname=${encodeURIComponent(id)}`
};
const SKYSERVER: Page = {
	label: m.source_sdss_skyserver_name,
	href: (id) => `https://skyserver.sdss.org/dr17/VisualTools/explore/summary?sid=${id}`
};

/** The shown catalogues, in the order of their rows, by catalogue and release,
 *  or by catalogue alone for every release. */
const CATALOGUES: Record<string, Catalogue> = {
	// SIMBAD has no DR4 ids yet.
	'gaia/dr4': { label: m.star_xid_gaia_dr4 },
	// The DR3 id that the DR4 row claims. SIMBAD and the papers use it.
	'gaia/dr3': { label: m.star_xid_gaia_dr3, simbad: 'Gaia DR3 ' },
	'hip/2007': { label: m.star_xid_hip, simbad: 'HIP ' },
	'hd/1949': { label: m.star_xid_hd, simbad: 'HD ' },
	'iau/wgsn': { label: m.star_xid_iau },
	'star-system/msc': { label: m.star_xid_msc },
	'star-system/wds': { label: m.star_xid_wds },
	// A component that the catalogue gives by position only: "20322+4127 B".
	'msc/component': { label: m.star_xid_msc },
	'wds/component': { label: m.star_xid_wds },
	'atnf/psrcat': { label: m.star_xid_atnf, simbad: 'PSR ' },
	'mcgill/magnetar': { label: m.star_xid_mcgill },
	'gpps/number': { label: m.star_xid_gpps },
	// The X-ray binary catalogues name a binary as SIMBAD does, but not always
	// the object that SIMBAD gives that name.
	'fortin-lmxb/2024': { label: m.source_fortin_lmxb_name },
	'fortin-hmxb/2023': { label: m.source_fortin_hmxb_name },
	'watchdog/2016': { label: m.star_xid_watchdog },
	'blackcat/2016': { label: m.star_xid_blackcat },
	'pgc/leda': { label: m.star_xid_pgc, simbad: 'PGC ' },
	'pgc-group/1pgc': { label: m.star_xid_1pgc },
	'pgc-association/1pgc': { label: m.star_xid_1pgc },
	'lvdb/key': { label: m.star_xid_lvdb },
	'lvg/name': { label: m.star_xid_lvg },
	'hecate/pgc': { label: m.star_xid_hecate },
	'cosmicflows-4/pgc': { label: m.star_xid_cosmicflows },
	'ned-lvs/name': { label: m.star_xid_ned_lvs, page: NED },
	'desi/targetid': { label: m.star_xid_desi },
	'sdss/specobjid': { label: m.star_xid_sdss, page: SKYSERVER },
	'tempel-group/2017': { label: m.star_xid_tempel },
	'tempel-galaxy/2017': { label: m.star_xid_tempel },
	'aco/1989': { label: m.star_xid_abell },
	'mscc-cluster/2014': { label: m.star_xid_mscc },
	'mcxc/ii': { label: m.star_xid_mcxc },
	'psz2/2016': { label: m.star_xid_psz2 },
	'erass1/dr1': { label: m.star_xid_erass1 },
	'mscc/2014': { label: m.star_xid_mscc },
	'sscc/2014': { label: m.star_xid_sscc },
	'einasto-scl/2001': { label: m.star_xid_einasto },
	// A catalogue whose release is a version: any release.
	baumgardt: { label: m.star_xid_baumgardt },
	'harris/2010': { label: m.star_xid_harris },
	'hunt-reffert-clusters/2024': { label: m.star_xid_hunt_reffert },
	mocadb: { label: m.star_xid_mocadb },
	ucc: { label: m.star_xid_ucc },
	'quintana/2026': { label: m.star_xid_quintana },
	'wright/2020': { label: m.star_xid_wright },
	'bica/2008': { label: m.star_xid_bica_2008 },
	'bica/2020': { label: m.star_xid_bica_2020 },
	'bologna-rbc': { label: m.star_xid_bologna },
	// The nebula catalogues that mint IDs (`extrasolar/nebulae/ingest.py`).
	hash: { label: m.nebula_xid_hash },
	green: { label: m.nebula_xid_green, simbad: 'SNR ' },
	'wise-hii': { label: m.nebula_xid_wise },
	'wang-2025': { label: m.nebula_xid_wang },
	vdb: { label: m.nebula_xid_van_den_bergh, designation: 'vdB ', simbad: 'vdB ' },
	vdbh: { label: m.nebula_xid_van_den_bergh_herbst, designation: 'vdBH ', simbad: 'VdBH ' },
	magakian: { label: m.nebula_xid_magakian, designation: '[M2003] ', simbad: '[M2003] ' },
	hh: { label: m.nebula_xid_reipurth, simbad: '' },
	sh2: { label: m.nebula_xid_sharpless, designation: 'Sh 2-', simbad: 'Sh 2-' },
	rcw: { label: m.nebula_xid_rcw, designation: 'RCW ', simbad: 'RCW ' },
	lbn: { label: m.nebula_xid_lbn, designation: 'LBN ', simbad: 'LBN ' },
	ced: { label: m.nebula_xid_cederblad, designation: 'Ced ', simbad: 'Ced ' },
	ldn: { label: m.nebula_xid_ldn, designation: 'LDN ', simbad: 'LDN ' },
	barnard: { label: m.nebula_xid_barnard, designation: 'B ', simbad: 'Barnard ' },
	tgu: { label: m.nebula_xid_dobashi },
	'bozzetto-2017': { label: m.nebula_xid_mcsnr, simbad: '' },
	'maggi-2019': { label: m.nebula_xid_mcsnr, simbad: '' },
	// SIMBAD knows the NGC and IC numbers, not the addendum's ("B 33", "C 99").
	openngc: { label: m.nebula_xid_openngc, simbad: (id) => (/^(?:NGC|IC) /.test(id) ? id : null) }
};

/** The catalogues that join the Point source row hold their ids in its columns.
 *  PASTEL and the GCVS name a star as SIMBAD does, so SIMBAD finds the star by
 *  that name. `simbad` is what SIMBAD writes before it, null where it does not
 *  know the id. */
const JOINED_IDS: [column: string, label: () => string, simbad: string | null][] = [
	['pastel_designation', m.star_xid_pastel, ''],
	['apogee_id', m.star_xid_apogee, null],
	['lamost_id', m.star_xid_lamost, null],
	['gcvs_name', m.star_xid_gcvs, 'V* ']
];

/** Cross-ids not shown. A SIMBAD oid, a NASA Exoplanet Archive row, the keys of
 *  the galaxy list and the claim that keeps the ID of a system, a held star or
 *  a galaxy's central black hole are internal keys. A literature key, the
 *  other planet catalogues' keys, the claim of an X-ray binary that Gaia does
 *  not see, the key of a white dwarf in its catalogue and Walton's id of a ULX
 *  repeat another id or the name of the star. The ULX row gives the ids of the
 *  three X-ray catalogues. */
const HIDDEN_CATALOGUES = new Set([
	'simbad/oid',
	'literature/star',
	'galaxy/key',
	'galaxy/claim',
	'black-hole/host',
	'nasa-exoplanet-archive/pscomppars',
	'exoplanet-eu/catalog',
	'open-exoplanet-catalogue/systems',
	'star-system/simbad',
	'star-system/el-badry',
	'star-system/primary',
	'star-system/member',
	'star-system/fortin-lmxb',
	'star-system/fortin-hmxb',
	'star-system/watchdog',
	'star-system/blackcat',
	'star-system/xrb-papers',
	'xrb-papers/2026',
	'walton-2022-ulx/2022',
	'gentile-fusillo/2021',
	'obrien/2024',
	'desi-white-dwarfs/dr1'
]);

// Harvard's mirror: Strasbourg's SIMBAD is down since the CDS incident of December 2026.
const SIMBAD = 'https://simbad.cfa.harvard.edu/simbad/sim-id?Ident=';
/** SIMBAD's object-type prefix, as in "* alf CMa" or "Cl* NGC 188 1": not part
 *  of the name. */
const SIMBAD_TYPE_PREFIX = /^(?:[A-Za-z]*\*+|NAME) /;
/** The links section shows the Wikidata item, from the object entry. */
const LINKED_CATALOGUES = new Set(['wikidata']);
const CATALOGUE_ORDER = Object.values(CATALOGUES);

/** The catalogue of a cross-id: its release's, else its catalogue's. */
function catalogueOf(x: CrossId): Catalogue | undefined {
	return CATALOGUES[`${x.catalogue}/${x.release}`] ?? CATALOGUES[x.catalogue];
}

/** Shown catalogues come first, in CATALOGUES order. */
function catalogueRank(x: CrossId): number {
	const catalogue = catalogueOf(x);
	return catalogue ? CATALOGUE_ORDER.indexOf(catalogue) : CATALOGUE_ORDER.length;
}

function crossIdRow(x: CrossId): StarRowEntry | null {
	if (HIDDEN_CATALOGUES.has(`${x.catalogue}/${x.release}`)) return null;
	const catalogue = catalogueOf(x);
	if (!catalogue) return { label: `${x.catalogue} ${x.release}`, value: x.catalogueId };
	return {
		label: catalogue.label(),
		value: (catalogue.designation ?? '') + x.catalogueId,
		labelIsName: true
	};
}

/** Catalogue identifiers shown with the object's other links. */
export function starIdentifiers(record: ExtrasolarRecord): StarRowEntry[] {
	const ps = pointSource(record);
	const ulx = record.rows.get(ULX_SLUG);
	return rows([
		...record.metadata.crossIds
			.filter((x) => !LINKED_CATALOGUES.has(x.catalogue))
			.sort((a, b) => catalogueRank(a) - catalogueRank(b))
			.map(crossIdRow),
		...JOINED_IDS.map(([column, label]) =>
			row(label(), ps?.text(column)?.replace(SIMBAD_TYPE_PREFIX, ''))
		),
		row(m.star_xid_spicy(), ps?.number('spicy_id')?.toString()),
		...ULX_DESIGNATIONS.map(([column, label]) => row(label(), ulx?.text(column)))
	]);
}

/** The object's pages in other datasets: SIMBAD's, found by the first id that
 *  SIMBAD knows in the order of the identifier rows, then one page per
 *  catalogue service. */
export function starLinks(record: ExtrasolarRecord): { href: string; label: string }[] {
	const ps = pointSource(record);
	const crossIds = record.metadata.crossIds.toSorted((a, b) => catalogueRank(a) - catalogueRank(b));
	const names = [
		...crossIds.map((x) => {
			const simbad = catalogueOf(x)?.simbad;
			if (simbad === undefined) return null;
			return typeof simbad === 'string' ? simbad + x.catalogueId : simbad(x.catalogueId);
		}),
		...JOINED_IDS.map(([column, , simbad]) => {
			const id = ps?.text(column);
			return simbad !== null && id ? simbad + id : null;
		})
	];
	const name = names.find((n) => !!n);
	const links: { href: string; label: string }[] = name
		? [{ href: SIMBAD + encodeURIComponent(name), label: m.source_simbad_name() }]
		: [];
	const pages = new Set<Page>();
	for (const x of crossIds) {
		const page = catalogueOf(x)?.page;
		if (!page || pages.has(page)) continue;
		pages.add(page);
		links.push({ href: page.href(x.catalogueId), label: page.label() });
	}
	return links;
}

/** Names from the planet catalogues belong with the object's other names. */
export function starAliases(record: ExtrasolarRecord): string[] {
	const name = pointSource(record)?.text('host_name');
	return name && name !== record.metadata.name ? [name] : [];
}

export function units() {
	return {
		mas: m.symbol_milliarcsecond(),
		masPerYear: m.symbol_milliarcsecond_per_year(),
		ly: m.symbol_light_year(),
		kms: m.symbol_kilometre_per_second(),
		dex: m.symbol_dex(),
		km: formatUnit('kilometre', true),
		gigayear: m.symbol_gigaannum()
	};
}

/** Rows whose value is there; a null value leaves its row out. */
export function rows(entries: (StarRowEntry | null)[]): StarRowEntry[] {
	return entries.filter((entry): entry is StarRowEntry => entry !== null);
}

export function row(
	label: string,
	value: string | null | undefined,
	href?: string
): StarRowEntry | null {
	return value ? { label, value, href } : null;
}

function measured(
	ps: TableRow,
	label: string,
	name: string,
	error: string | number | null,
	unit = '',
	decimals = 2
): StarRowEntry | null {
	const value = ps.number(name);
	if (value === null) return null;
	const err = typeof error === 'string' ? ps.number(error) : error;
	return { label, value: plusMinus(value, err, unit, decimals) };
}

/** A value with its percentiles, times `scale`. `power` as for
 *  `formatMeasuredQuantity`. */
function boundedValue(
	value: number,
	lower: number | null,
	upper: number | null,
	unit: string,
	scale: number,
	power?: number
): string {
	if (scale === 1) return withBounds(value, lower, upper, unit);
	return lower === null || upper === null
		? formatMeasuredQuantity({ value: value * scale, unit, power, maxSignificantDigits: 3 })
		: withBounds(value * scale, lower * scale, upper * scale, unit, true, power);
}

function bounded(
	ps: TableRow,
	label: string,
	name: string,
	unit = '',
	scale = 1,
	power?: number
): StarRowEntry | null {
	const value = ps.number(name);
	if (value === null) return null;
	const [lower, upper] = [ps.number(`${name}_lower`), ps.number(`${name}_upper`)];
	return { label, value: boundedValue(value, lower, upper, unit, scale, power) };
}

/** The column whose bounds a radius has on the Point source row, by its source. */
const FIT_RADII: Partial<Record<StarRadiusSource, string>> = {
	'literature-relation': 'radius_relation',
	'gaia-dr4-flame': 'radius_flame',
	'gaia-dr4-flame-spec': 'radius_flame_spec',
	'gaia-dr4-gspphot': 'radius_gspphot'
};
const CATALOGUE_RADII = new Set<StarRadiusSource>([
	'nasa-exoplanet-archive',
	'exoplanet-eu',
	'open-exoplanet-catalogue'
]);

/**
 * The diameter row of a star's radius, the same on a star's page and a held
 * star's. A Gaia radius and a relation estimate take their bounds from the
 * Point source row `fit`, a catalogue's its `error`.
 */
export function diameterRow(
	radius: StarRadius | null,
	fit: TableRow | null,
	error: number | null
): StarRowEntry | null {
	if (!radius) return null;
	const { solar, source } = radius;
	const { km } = units();
	const scale = 2 * SOLAR_RADIUS_KM;
	const column = fit && FIT_RADII[source];
	const value = column
		? boundedValue(solar, fit.number(`${column}_lower`), fit.number(`${column}_upper`), km, scale)
		: CATALOGUE_RADII.has(source)
			? cataloguedValue(float32Value(solar)!, float32Value(error), km, scale)
			: formatMeasuredQuantity({ value: solar * scale, unit: km, maxSignificantDigits: 3 });
	return {
		label: source === 'gaia-dr4-gspphot' ? m.star_row_diameter_photometric() : m.diameter(),
		...diameterReading(solar * scale, { text: value })
	};
}

/** A quantity in solar units, in SI on the power of ten of its value, and the
 *  reading of that SI value and its errors. */
interface SolarQuantity {
	label: () => string;
	definition?: () => string;
	unit: () => string;
	perSolar: number;
	read: (
		si: number,
		options: { text: string; upperError: number | null; lowerError: number | null }
	) => Reading;
}

const SOLAR_MASS: SolarQuantity = {
	label: m.star_stat_mass,
	unit: () => formatUnit('kilogram', true),
	perSolar: SOLAR_MASS_KG,
	read: massReading
};

const SOLAR_LUMINOSITY: SolarQuantity = {
	label: m.star_stat_luminosity,
	definition: m.tooltip_luminosity,
	unit: m.symbol_watt,
	perSolar: SOLAR_LUMINOSITY_W,
	read: luminosityReading
};

/** A value in solar units, in SI, with its comparison in the tooltip. Its
 *  `_lower` and `_upper` columns bound it. A `catalogue` value keeps the
 *  figures that the planet catalogue gives. */
function solarRow(
	ps: TableRow,
	quantity: SolarQuantity,
	name: string,
	catalogue = false
): StarRowEntry | null {
	const solar = ps.number(name);
	if (solar === null) return null;
	const si = solar * quantity.perSolar;
	const args = [ps, quantity.label(), name, quantity.unit()] as const;
	const power = powerOfTen(si, 3);
	const row = catalogue
		? catalogued(...args, null, quantity.perSolar, power)
		: bounded(...args, quantity.perSolar, power);
	const errors = catalogue
		? null
		: boundErrors(solar, ps.number(`${name}_lower`), ps.number(`${name}_upper`));
	const inSi = (error: number | undefined) =>
		error === undefined ? null : error * quantity.perSolar;
	return {
		...row!,
		...quantity.read(si, {
			text: row!.value,
			upperError: inSi(errors?.upperError),
			lowerError: inSi(errors?.lowerError)
		}),
		definition: quantity.definition?.()
	};
}

const METALLICITY_LABELS: Record<MetallicityQuantity, () => string> = {
	mh: m.star_row_metallicity,
	feh: m.star_row_metallicity_feh
};

/** The preferred metallicity row. */
function metallicityRows(ps: TableRow, orbit: TableRow | null, dex: string): StarRowEntry[] {
	const chosen = chooseMetallicity(ps, orbit, dex);
	if (chosen === null) return [];
	return [
		{
			label: METALLICITY_LABELS[chosen.quantity](),
			value: chosen.value,
			tooltip: metallicityComparison(chosen.dex, chosen.quantity)
		}
	];
}

/** An age in Gyr with its bounds, and when the star formed. */
function ageRow(ps: TableRow, name: string): StarRowEntry | null {
	const gyr = ps.number(name);
	if (gyr === null) return null;
	const [lower, upper] = [ps.number(`${name}_lower`), ps.number(`${name}_upper`)];
	return {
		label: m.star_row_age(),
		...ageReading((unit) => withBounds(gyr, lower, upper, unit))
	};
}

/** A paper's age of the star, or of its system for a star that the paper
 *  does not date itself. */
function literatureAgeRow(ps: TableRow): StarRowEntry | null {
	const age = literatureAge(ps);
	const printed = age && printedAge(age);
	if (!printed) return null;
	const system = ps.flag('age_literature_system');
	return { label: system ? m.star_row_system_age() : m.star_row_age(), ...printed };
}

/** The age of the star in the first age catalogue that dates it. */
function catalogueAgeRow(ps: TableRow): StarRowEntry | null {
	const found = catalogueAge(ps);
	const printed = found && printedAge(found.age);
	return printed ? { label: m.star_row_age(), ...printed } : null;
}

/** A planet catalogue's age of its host in Gyr, and when the star formed. */
export function hostAgeRow(age: number | null): StarRowEntry | null {
	const gyr = float32Value(age);
	if (gyr === null) return null;
	return {
		label: m.star_row_age(),
		...ageReading((unit) => cataloguedValue(gyr, null, unit, 1))
	};
}

/** The percentiles of a temperature (K), where they do not round alike. */
function temperatureBounds(low: number | null, high: number | null): string | undefined {
	if (low === null || high === null) return undefined;
	const lowK = { value: low, unit: 'kelvin' };
	const highK = { value: high, unit: 'kelvin' };
	if (formatTemperature(lowK) === formatTemperature(highK)) return undefined;
	return ltrIsolate(formatTemperatureRange(lowK, highK));
}

/** The centre temperature of an interior block: its range, else its value. */
export function centreTemperature(block: InteriorBlock): string | null {
	const range = block.centre_temperature_range_k;
	if (range) return formatKelvinRange(range[0], range[1]);
	const value = block.centre_temperature_k;
	return value === undefined ? null : formatKelvin(value);
}

export function epochLabel(epoch: number): string {
	const year = Number(epoch.toPrecision(FLOAT32_DIGITS));
	return `J${Number.isInteger(year) ? year.toFixed(1) : String(year)}`;
}

function pointSource(record: ExtrasolarRecord): TableRow | null {
	return record.rows.get(POINT_SOURCE_SLUG) ?? null;
}

/** The row that places a record: its Point source row, else the Pulsar
 *  timing row of a pulsar whose home it is. */
function placingRow(record: ExtrasolarRecord): TableRow | null {
	const timing = record.home === PULSAR_TIMING_SLUG ? record.rows.get(PULSAR_TIMING_SLUG) : null;
	return pointSource(record) ?? timing ?? null;
}

/** A spectral type, a catalogue code, as an LTR isolate. In RTL text the
 *  punctuation at its ends ("A0m...", "B8Ia:") then stays in place. */
export function spectralType(code: string | null): string | null {
	return code ? ltrIsolate(code) : null;
}

/** The name of FLAME's stage on the BaSTI tracks. The DR4 data model gives
 *  "490 = base of the red giant branch (RGB)". */
function evolutionaryStage(index: number): string {
	if (index < 390) return m.star_stage_main_sequence();
	if (index < 420) return m.star_stage_turn_off();
	if (index < 490) return m.star_stage_subgiant();
	return m.star_stage_giant();
}

type FlameRows = Record<'age' | 'stage' | 'redshift', StarRowEntry | null>;

/** The rows of one FLAME run; none for a compact star, which FLAME fits as a
 *  normal star. The age and the stage come from the mass's fit, so a run
 *  with no mass shows neither. A run with a mass under 0.5 M☉ shows no age:
 *  FLAME flags that age as very uncertain.
 *  The mass row is {@link massRow}, the diameter row {@link diameterRow}. */
function flameRows(ps: TableRow, u: ReturnType<typeof units>, run: FlameRun): FlameRows {
	if (isCompact(ps)) return { age: null, stage: null, redshift: null };
	const column = (name: string) => `${name}_flame${run}`;
	const fit = ps.number(column('mass')) !== null;
	const stage = ps.number(column('evolstage'));
	return {
		age: fit && !flameLowMass(ps, run) ? ageRow(ps, column('age')) : null,
		stage:
			fit && stage !== null ? row(m.star_row_evolutionary_stage(), evolutionaryStage(stage)) : null,
		redshift: bounded(ps, m.star_row_gravitational_redshift(), column('gravredshift'), u.kms)
	};
}

/** The row of the mass that {@link starMass} chooses. A FLAME or paper mass
 *  shows its bounds, a planet catalogue's mass its figures. */
function massRow(ps: TableRow): StarRowEntry | null {
	const mass = starMass(ps);
	if (!mass) return null;
	return solarRow(ps, SOLAR_MASS, mass.source, mass.source === 'host_mass');
}

/** The Teff sources that read a B − V colour. Their values are estimates. */
const ESTIMATED_TEFF = new Set(['casagrande-2010', 'flower-1996']);
/** The luminosity source that reads a V magnitude through a bolometric correction. */
const ESTIMATED_LUMINOSITY = 'bolometric-correction';
/** The V source that converts Gaia's G and BP − RP. */
const CONVERTED_V = 'riello-2021';
/** The `extinction_source` of an absolute V that takes no A_V for want of one. */
const UNKNOWN_EXTINCTION = 'unknown';

function estimatedTeff(ps: TableRow): boolean {
	return ESTIMATED_TEFF.has(ps.text('teff_source') ?? '');
}

function estimatedLuminosity(ps: TableRow): boolean {
	return ps.text('luminosity_source') === ESTIMATED_LUMINOSITY;
}

/** The photosphere of a star, for a section's temperature scale. */
export interface StarTemperature {
	temperatures: Temperatures;
	/** The bounds of the reading. */
	valueTooltip?: string;
	/** Why the reading is an estimate. */
	estimatedNote?: string;
}

/** The temperature scale of a Teff in K. */
export function photosphere(
	k: number | null,
	estimated = false,
	valueTooltip?: string
): StarTemperature | undefined {
	if (k === null) return undefined;
	return {
		temperatures: {
			readings: [{ part: 'photosphere', kind: 'mean', k }],
			origin: estimated ? 'estimated' : 'measured'
		},
		valueTooltip,
		estimatedNote: estimated ? m.tooltip_star_teff_estimated() : undefined
	};
}

function teffScale(ps: TableRow): StarTemperature | undefined {
	return photosphere(
		ps.number('teff'),
		estimatedTeff(ps),
		temperatureBounds(ps.number('teff_lower'), ps.number('teff_upper'))
	);
}

/** cm/s² in one m/s². */
const CM_PER_M = 100;

/** The photosphere gravity of a log g in log(cm/s²) with its bounds, in
 *  gees as the Sun's reads, and in SI on the value. */
export function gravityRow(
	logg: number | null,
	lower: number | null = null,
	upper: number | null = null
): StarRowEntry | null {
	if (logg === null) return null;
	const gees = (log: number) => 10 ** log / CM_PER_M / G0_M_S2;
	const text =
		lower === null || upper === null
			? undefined
			: withBounds(gees(logg), gees(lower), gees(upper), m.symbol_standard_gravity(), true);
	return {
		label: m.gravity_photosphere(),
		...gravityReading(10 ** logg / CM_PER_M, 'photosphere', { text })
	};
}

function luminosityRow(ps: TableRow): StarRowEntry | null {
	const entry = solarRow(ps, SOLAR_LUMINOSITY, 'luminosity');
	if (!entry || !estimatedLuminosity(ps)) return entry;
	return { ...entry, note: m.exoplanet_estimated() };
}

/** The tooltip of an absolute V from a converted V or with no known extinction. */
function absoluteVTooltip(ps: TableRow): string | undefined {
	const converted = ps.text('apparent_v_source') === CONVERTED_V;
	const unknown = ps.text('extinction_source') === UNKNOWN_EXTINCTION;
	if (converted && unknown) return m.star_absolute_v_converted_no_extinction();
	if (converted) return m.star_absolute_v_converted();
	return unknown ? m.star_absolute_v_no_extinction() : undefined;
}

/** A paper's magnitude of a neutron star, in the band that the paper prints.
 *  A variable source has the middle of its brightest and faintest
 *  detections, which the row shows too. */
function paperMagnitudeRow(ps: TableRow): StarRowEntry | null {
	const value = float32Value(ps.number('mag_literature'));
	const band = ps.text('mag_literature_band');
	if (value === null || band === null) return null;
	const brightest = float32Value(ps.number('mag_literature_brightest'));
	const faintest = float32Value(ps.number('mag_literature_faintest'));
	const error = float32Value(ps.number('mag_literature_error'));
	const system = ps.text('mag_literature_system');
	const variable = brightest !== null && faintest !== null;
	const tooltip = [
		variable ? m.star_mag_variable() : null,
		system ? m.star_mag_system({ system }) : null
	].filter(Boolean);
	return {
		label: m.star_row_apparent_band({ band }),
		definition: m.tooltip_apparent_magnitude(),
		value: variable
			? formatValueSpan(
					value,
					brightest,
					faintest,
					Math.max(fractionDigits(brightest), fractionDigits(faintest)),
					{ unit: '' }
				)
			: formatCatalogueQuantity(value, error, error, ''),
		tooltip: tooltip.length > 0 ? tooltip.join(' ') : undefined
	};
}

/** The V magnitude and the absolute V magnitude of a point, and a paper's
 *  magnitude. A paper's V takes the place of the point's V. */
function magnitudeRows(ps: TableRow): (StarRowEntry | null)[] {
	const apparent = ps.number('apparent_v');
	const absolute = ps.number('absolute_v');
	const paper = paperMagnitudeRow(ps);
	const paperV = paper !== null && ps.text('mag_literature_band') === 'V';
	return [
		paper,
		apparent === null || paperV
			? null
			: {
					label: m.star_row_apparent_v(),
					definition: m.tooltip_apparent_magnitude(),
					value: plusMinus(apparent, null),
					tooltip: ps.text('apparent_v_source') === CONVERTED_V ? m.star_v_converted() : undefined
				},
		absolute === null
			? null
			: {
					label: m.star_row_absolute_v(),
					definition: m.tooltip_absolute_magnitude(),
					value: plusMinus(absolute, null),
					tooltip: absoluteVTooltip(ps)
				}
	];
}

/** Gaia's variability flag of a point. */
function variabilityRow(ps: TableRow): StarRowEntry | null {
	const variable = ps.text('phot_variable_flag') === 'VARIABLE';
	return row(m.star_row_variability(), variable ? m.star_variable() : null);
}

/** g/cm³ of one solar mass in a sphere of one solar radius. */
const SOLAR_MEAN_DENSITY =
	(SOLAR_MASS_KG * 1000) / ((4 / 3) * Math.PI * (SOLAR_RADIUS_KM * 1e5) ** 3);
/** Densities outside this range (g/cm³) read on their power of ten. A red
 *  giant is a ten-millionth of water, and a white dwarf a million times it. */
const PLAIN_DENSITY: [number, number] = [0.01, 1e4];

/** The mean density of `mass` M☉ in a sphere of `radius` R☉. */
export function meanDensityRow(mass: number | null, radius: number | null): StarRowEntry | null {
	if (mass === null || radius === null || !(radius > 0)) return null;
	const density = (mass / radius ** 3) * SOLAR_MEAN_DENSITY;
	const plain = density >= PLAIN_DENSITY[0] && density < PLAIN_DENSITY[1];
	const text = formatMeasuredQuantity({
		value: density,
		unit: formatUnit('gram_per_cubic_centimetre', true),
		maxSignificantDigits: 3,
		power: plain ? undefined : powerOfTen(density, 3)
	});
	return { label: m.property_name_density(), ...densityReading(density, { text }) };
}

/** Distance group sources as sure as a 5σ parallax: a distance chosen from a
 *  paper and a 5σ SIMBAD parallax. */
const SURE_SOURCES = new Set([LITERATURE, 'simbad-parallax']);

/** Why a system's distance of `method` is uncertain; undefined for a paper,
 *  measured parallaxes or a catalogue's measure. */
export function sharedUncertainty(method: string | null): string | undefined {
	if (method === 'system-flagged') return m.star_distance_suspect();
	if (method === 'system-estimate') return m.star_distance_uncertain();
	return undefined;
}

/** Why a distance is of low accuracy, by its `distance_method`. */
const LOW_ACCURACY: Record<string, () => string> = {
	ymw16: m.tooltip_pulsar_distance_ymw16,
	bounds: m.tooltip_pulsar_distance_bounds,
	galaxy: m.tooltip_distance_galaxy
};

/** The sources of a pulsar's timing distance. A pulsar's Point source row
 *  with no distance group reads that of its Pulsar timing row. */
const TIMING_DISTANCE_SOURCES = new Set(['atnf-psrcat', 'mcgill-magnetars', 'fast-gpps']);

/** The `distance_method`s of an X-ray binary's measured distance: a paper's
 *  radio parallax and its globular cluster's distance. */
const XRAY_MEASURED_METHODS = new Set(['parallax', 'cluster']);

/** Whether `distance` is a compact object's measured distance: a pulsar's
 *  timing distance, or an X-ray binary's of XRAY_MEASURED_METHODS. */
function measuredCompact(distance: StarDistance | null, row: TableRow): boolean {
	if (distance?.from !== 'group') return false;
	const source = distance.source ?? '';
	return (
		TIMING_DISTANCE_SOURCES.has(source) ||
		(X_RAY_BINARY_SOURCES.has(source) &&
			XRAY_MEASURED_METHODS.has(row.text('distance_method') ?? ''))
	);
}

/** Why a distance of `method` is of low accuracy; undefined for any other. */
export function distanceReason(method: string | null): string | undefined {
	return LOW_ACCURACY[method ?? '']?.();
}

const SURFACE_CITATIONS: Record<SurfaceWork, () => string> = {
	lmc: m.cite_pietrzynski_2019,
	smc: m.cite_graczyk_2020,
	jacyszynDobrzeniecka2016: m.cite_jacyszyn_dobrzeniecka_2016,
	jacyszynDobrzeniecka2017: m.cite_jacyszyn_dobrzeniecka_2017,
	padoan2001: m.cite_padoan_2001,
	choi2018: m.cite_choi_2018,
	saroon2022: m.cite_saroon_2022
};

const cite = (works: SurfaceWork[]) => works.map((work) => SURFACE_CITATIONS[work]()).join('; ');

/** Where a depth from a Cloud's surface comes from and what it does not
 *  know, in words. */
export function surfaceReason(depth: CloudDepth): string {
	const cloud = depth.cloud === 'lmc' ? m.magellanic_cloud_large() : m.magellanic_cloud_small();
	const parts = [m.tooltip_distance_surface({ cloud, sources: cite(modelWorks(depth)) })];
	if (depth.floored) parts.push(m.tooltip_distance_surface_floored());
	if (depth.warped) parts.push(m.tooltip_distance_surface_warp({ sources: cite(WARP_WORKS) }));
	return parts.join(' ');
}

/** Why the group distance of `row` is of low accuracy; undefined for any other
 *  distance. A depth from a Cloud's surface names its model. */
function lowAccuracy(distance: StarDistance | null, row: TableRow): string | undefined {
	if (distance?.from !== 'group') return undefined;
	const depth = cloudDepth(row);
	return depth ? surfaceReason(depth) : distanceReason(row.text('distance_method'));
}

/** Why the distance of `row` is uncertain; undefined for one from a 5σ
 *  parallax, a sure source, or a compact object's measured distance. */
function uncertainty(distance: StarDistance | null, row: TableRow): string | undefined {
	const reason = lowAccuracy(distance, row);
	if (reason || measuredCompact(distance, row)) return reason;
	if (distance?.source === STAR_SYSTEMS) return sharedUncertainty(row.text('distance_method'));
	if (!distance || distance.from === 'parallax' || SURE_SOURCES.has(distance.source ?? '')) {
		return undefined;
	}
	return distance.from === 'suspect parallax'
		? m.star_distance_suspect()
		: m.star_distance_uncertain();
}

/** The note of a distance from the star's system. The parallax row shows the
 *  star's own parallax, so the two do not agree. Only rows carry it: a card
 *  note is one line, too narrow for it. */
function systemNote(distance: StarDistance | null): string | undefined {
	return distance?.source === STAR_SYSTEMS ? m.star_distance_system() : undefined;
}

/** A distance card. */
export function distanceStat(pc: number, tooltip?: string): Stat {
	return {
		label: m.star_stat_distance(),
		value: joinParts({ value: sigFigures(pc * PC_LY), unit: units().ly }),
		tooltip
	};
}

/** A distance card, and why its distance is of low accuracy. */
export interface DistanceCard {
	card: Stat | null;
	reason: string | undefined;
}

/** The distance card of a record with a Point source row. The accuracy card
 *  gives the reason of a low accuracy, so the distance card does not. */
export function pointDistanceStat(ps: TableRow, orbit: TableRow | null): DistanceCard {
	const distance = starDistance(ps, orbit);
	const reason = lowAccuracy(distance, ps);
	return {
		card: distance && distanceStat(distance.pc, reason ? undefined : uncertainty(distance, ps)),
		reason
	};
}

/** At most three of `cards`. An accuracy card keeps the distance card and the
 *  first other card, as a small body's condition code does. A distance of low
 *  accuracy gives one with the reason, else `accuracy` is it. */
export function withAccuracy(
	cards: (Stat | null)[],
	distance: DistanceCard,
	accuracy?: Stat
): Stat[] {
	const shown = cards.filter((card): card is Stat => card !== null);
	const card: Stat | undefined = distance.reason
		? {
				label: m.position_accuracy(),
				value: m.position_accuracy_low(),
				tooltip: distance.reason,
				dot: 'bg-rose-400'
			}
		: accuracy;
	if (!card) return shown.slice(0, 3);
	const other = shown.find((found) => found !== distance.card);
	return [...shown.filter((found) => found === distance.card || found === other), card];
}

/** The diameter card of a star of `radius` solar radii. */
export function diameterStat(radius: number): Stat {
	return {
		label: m.diameter(),
		...diameterReading(2 * radius * SOLAR_RADIUS_KM, { compact: true })
	};
}

/** The mass card of a star of `mass` solar masses. */
export function massStat(mass: number): Stat {
	return { label: m.star_stat_mass(), ...massReading(mass * SOLAR_MASS_KG) };
}

/** The three most useful available facts. */
export function starStats(record: ExtrasolarRecord): Stat[][] {
	const hole = centralHoleRow(record);
	if (hole) return centralHoleStats(hole);
	const ulx = ulxCandidateRow(record);
	if (ulx) return ulxStats(ulx);
	const ps = placingRow(record);
	if (!ps) return [];
	const neutron = neutronStar(record);
	if (neutron) {
		const distance = pointDistanceStat(ps, astrometricOrbit(record));
		return [withAccuracy([...neutronStarStats(neutron), distance.card], distance)];
	}
	const out: (Stat | null)[] = [];
	const radius = record.metadata.radius?.solar ?? null;
	const mass = starMass(ps)?.solar ?? null;
	if (radius !== null) out.push(diameterStat(radius));
	else if (mass !== null) out.push(massStat(mass));
	const distance = pointDistanceStat(ps, astrometricOrbit(record));
	if (distance.card) out.push(distance.card);
	const teff = starTeff(ps);
	const spType = spectralType(record.metadata.spectralType);
	if (teff !== null) {
		out.push({
			label: m.star_stat_temperature(),
			...starTemperatureReading(teff),
			note: estimatedTeff(ps) ? m.exoplanet_estimated() : undefined
		});
	} else if (spType) {
		out.push({ label: m.star_stat_spectral_type(), value: spType });
	}
	const luminosity = ps.number('luminosity');
	if (out.length < 3 && luminosity !== null) {
		out.push({
			label: m.star_stat_luminosity(),
			...luminosityReading(luminosity * SOLAR_LUMINOSITY_W),
			note: estimatedLuminosity(ps) ? m.exoplanet_estimated() : undefined
		});
	}
	const cards = withAccuracy(out, distance);
	return cards.length ? [cards] : [];
}

/** The interior of a star that the Structure tab draws. */
export type StarStructureRows = Pick<StarStructure, 'interior' | 'block'>;

/** The sections of rows, in panel order; an empty section is left out, but
 *  not one that links to the Structure tab. A galaxy's central black hole has
 *  the sections of its Black-hole mass row, a ULX candidate those of its ULX
 *  row, and another object that Walton et al. list adds the X-ray values of
 *  its ULX row. The point of a `node` holds several stars, so it gives only
 *  what is true of the point: the fits of its row assume one star.
 *  `structure` adds the centre of the star and the link to its Structure
 *  tab. */
export function starSections(
	record: ExtrasolarRecord,
	{ node, structure }: { node?: SystemNode; structure?: StarStructureRows | null } = {}
): StarSection[] {
	const hole = centralHoleRow(record);
	if (hole) return centralHoleSections(record, hole);
	const ulx = ulxCandidateRow(record);
	if (ulx) return ulxSections(record, ulx);
	const ps = pointSource(record);
	const pulsar = [...neutronStarSections(neutronStar(record)), ...pulsarSections(record)];
	let sections: StarSection[];
	if (ps) {
		sections = pointSourceSections(
			ps,
			record.metadata.radius,
			astrometricOrbit(record),
			spectralType(record.metadata.spectralType),
			units(),
			!node,
			structure ?? null,
			{ pulsar, whiteDwarf: whiteDwarfRows(record) }
		).filter((section) => section.rows.length > 0 || section.temperature || section.structure);
	} else {
		const timing = placingRow(record);
		const position = timing && positionSection(timing, null, units(), true);
		sections = [...pulsar, ...(position ? [position] : [])].filter((s) => s.rows.length > 0);
	}
	// `systemSections` adds a node's once its orbit is in.
	return node ? sections : withUlxSections(record, sections);
}

/** The sections of a pulsar's timing and of its binary orbit, or of the spin
 *  of the pulsar of an X-ray binary. */
function pulsarSections(record: ExtrasolarRecord): StarSection[] {
	const { timing, orbit } = pulsarRows(
		record.rows.get(PULSAR_TIMING_SLUG) ?? null,
		record.rows.get(X_RAY_BINARY_SLUG) ?? null
	);
	return [
		{ key: 'timing', title: m.exoplanet_method_pulsar_timing(), rows: timing },
		{ key: 'binary', title: m.orbit(), rows: orbit }
	];
}

/** Significant figures a float32 column holds: 1.4 reads back 1.39999998. */
const FLOAT32_DIGITS = 7;

export function float32Value(value: number | null): number | null {
	return value === null ? null : Number(value.toPrecision(FLOAT32_DIGITS));
}

/** A value of an exoplanet catalogue and its error, times `scale`, at the
 *  digits it gave. */
function cataloguedValue(
	value: number,
	err: number | null,
	unit: string,
	scale: number,
	power?: number
): string {
	if (scale === 1) return formatCatalogueQuantity(value, err, err, unit);
	// The catalogue's decimals hold in its own unit only; its figures hold in both.
	const scaledError = err === null ? null : err * scale;
	return formatMeasuredQuantity({
		value: value * scale,
		upperError: scaledError,
		lowerError: scaledError,
		unit,
		rawValue: value,
		roundLargeErrors: true,
		power
	});
}

function catalogued(
	ps: TableRow,
	label: string,
	name: string,
	unit = '',
	error: string | null = null,
	scale = 1,
	power?: number
): StarRowEntry | null {
	const value = float32Value(ps.number(name));
	if (value === null) return null;
	const err = error === null ? null : float32Value(ps.number(error));
	return { label, value: cataloguedValue(value, err, unit, scale, power) };
}

/** A distance with its bounds; with one bound or none, at the precision of a
 *  stat card rather than as an exact value. */
function distanceValue(distance: StarDistance, ly: string): string {
	const { lower, upper } = distance;
	if (lower !== null && upper !== null) {
		return withBounds(distance.pc * PC_LY, lower * PC_LY, upper * PC_LY, ly);
	}
	return joinParts({ value: sigFigures(distance.pc * PC_LY), unit: ly });
}

/** The centre temperature that the Interior section shows. A rough fit shows
 *  none. */
export function shownCentreTemperature(structure: StarStructureRows | null): string | null {
	return structure && structure.interior.tier !== ROUGH_TIER
		? centreTemperature(structure.block)
		: null;
}

/** The interior rows of a star: its mass, its mean density at `radius`, and
 *  the centre temperature of its interior. A section with layers links to the
 *  Structure tab. */
function interiorSection(
	ps: TableRow,
	radius: StarRadius | null,
	structure: StarStructureRows | null
): Pick<StarSection, 'rows' | 'structure'> {
	return {
		rows: rows([
			massRow(ps),
			meanDensityRow(starMass(ps)?.solar ?? null, radius?.solar ?? null),
			row(m.temperature_of_core(), shownCentreTemperature(structure))
		]),
		structure: structure?.block.layers?.length ? true : undefined
	};
}

/** A planet catalogue's [Fe/H] of its host. */
export function hostMetallicityRow(metallicity: number | null): StarRowEntry | null {
	const dex = float32Value(metallicity);
	if (dex === null) return null;
	return {
		label: m.exoplanet_row_metallicity(),
		value: cataloguedValue(dex, null, m.symbol_dex(), 1),
		tooltip: metallicityComparison(dex, 'feh')
	};
}

/** Where the row places its object. A Pulsar timing row has the columns of
 *  this section under the names of Point source. */
function positionSection(
	ps: TableRow,
	orbit: TableRow | null,
	u: ReturnType<typeof units>,
	oneStar: boolean
): StarSection {
	const ra = ps.number('ra');
	const dec = ps.number('dec');
	const epoch = ps.number('epoch');
	const distance = starDistance(ps, orbit);
	// The parallax behind the distance, else the 5σ parallax the row has.
	const used = distance?.parallax ?? distanceParallax(ps, orbit);
	const position: (StarRowEntry | null)[] = [
		ra !== null && dec !== null
			? {
					label: m.star_row_ra(),
					value: withError(
						formatRightAscension(ra, dec, ps.number('ra_error')),
						ps.number('ra_error'),
						u.mas
					)
				}
			: null,
		dec !== null
			? {
					label: m.star_row_dec(),
					value: withError(
						formatDeclination(dec, ps.number('dec_error')),
						ps.number('dec_error'),
						u.mas
					)
				}
			: null,
		epoch !== null ? { label: m.orbit_epoch(), value: epochLabel(epoch) } : null,
		used
			? { label: m.star_row_parallax(), value: plusMinus(used.parallax, used.error, u.mas, 2) }
			: measured(ps, m.star_row_parallax(), 'parallax', 'parallax_error', u.mas),
		distance !== null
			? {
					label: m.star_row_distance(),
					value: distanceValue(distance, u.ly),
					tooltip: uncertainty(distance, ps),
					note: systemNote(distance)
				}
			: catalogued(ps, m.star_row_distance(), 'host_distance', u.ly, 'host_distance_error', PC_LY),
		measured(ps, m.star_row_pm_ra(), 'pmra', 'pmra_error', u.masPerYear),
		measured(ps, m.star_row_pm_dec(), 'pmdec', 'pmdec_error', u.masPerYear),
		measured(ps, m.star_row_radial_velocity(), 'radial_velocity', 'radial_velocity_error', u.kms),
		oneStar ? bounded(ps, m.star_row_distance_photometric(), 'distance_gspphot', u.ly, PC_LY) : null
	];
	return { key: 'position', title: m.star_section_position(), rows: rows(position) };
}

function pointSourceSections(
	ps: TableRow,
	radius: StarRadius | null,
	orbit: TableRow | null,
	spType: string | null,
	u: ReturnType<typeof units>,
	oneStar: boolean,
	structure: StarStructureRows | null,
	compact: { pulsar: StarSection[]; whiteDwarf: ReturnType<typeof whiteDwarfRows> }
): StarSection[] {
	const position = positionSection(ps, orbit, u, oneStar);
	if (!oneStar) {
		return [
			...compact.pulsar,
			position,
			{
				key: 'brightness',
				title: m.star_section_brightness(),
				rows: rows([...magnitudeRows(ps), variabilityRow(ps)])
			}
		];
	}

	// TODO: Replace this precedence when the export supplies one canonical stellar fit.
	const fits = flameRuns(ps).map((run) => flameRows(ps, u, run));
	const fitted = (quantity: keyof FlameRows) => fits[0][quantity] ?? fits[1][quantity];

	// A paper on the star ranks first. The planet catalogue's age comes from a
	// study of the star, so it ranks before FLAME's grid fit, as the mass does
	// (`starMass`).
	const classification = rows([
		row(m.star_stat_spectral_type(), spType),
		fitted('stage'),
		...compact.whiteDwarf.classification,
		literatureAgeRow(ps) ??
			catalogueAgeRow(ps) ??
			hostAgeRow(ps.number('host_age')) ??
			fitted('age'),
		variabilityRow(ps)
	]);

	const metallicity = metallicityRows(ps, orbit, u.dex);
	const atmosphere = rows([
		...metallicity,
		metallicity.length === 0 ? hostMetallicityRow(ps.number('host_metallicity')) : null
	]);

	const surface = rows([
		diameterRow(radius, ps, ps.number('host_radius_error')),
		gravityRow(ps.number('logg'), ps.number('logg_lower'), ps.number('logg_upper')),
		luminosityRow(ps),
		...magnitudeRows(ps),
		fitted('redshift'),
		measured(ps, m.star_row_line_broadening(), 'vbroad', 'vbroad_error', u.kms)
	]);

	return [
		{ key: 'classification', title: m.classification(), rows: classification },
		...compact.pulsar,
		...compact.whiteDwarf.sections,
		{ key: 'atmosphere', title: m.atmosphere(), rows: atmosphere },
		{ key: 'surface', title: m.surface(), rows: surface, temperature: teffScale(ps) },
		{ key: 'interior', title: m.interior(), ...interiorSection(ps, radius, structure) },
		position
	];
}
