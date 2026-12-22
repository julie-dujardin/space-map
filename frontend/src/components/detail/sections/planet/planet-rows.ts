/**
 * What a planet's panel shows, from its record in the system file: the badges,
 * the stat cards and the sections of rows. A value shows at the precision of
 * its error, or at the digits the catalogue gives. A value that is assumed,
 * estimated, computed or a limit says so.
 */

import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import type { Planet } from '#lib/fetch/extrasolar/planets.ts';
import { localName } from '#lib/format/name.ts';
import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
import {
	earthRatio,
	errorDecimals,
	formatBound,
	formatLowerBound,
	formatMeasuredQuantity,
	formatUnit,
	fractionDigits,
	joinParts,
	scientificNotation,
	sigFigures
} from '#lib/format/quantities.ts';
import { formatTemperature, formatTemperatureRange } from '#lib/format/temperature.ts';
import { formatMeasuredMass, JUPITER_MASS_KG } from '#lib/format/mass.ts';
import { EARTH_IRRADIANCE_W_M2, irradianceUnit } from '#lib/format/light.ts';
import {
	densityReading,
	diameterReading,
	massReading,
	type Reading
} from '#lib/format/readings.ts';
import {
	earliestDate,
	formatIsoDate,
	formatJulianDate,
	parseIsoDate,
	sameYearDate
} from '#lib/format/date.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { starSourceName } from '#lib/credits/star-sources.ts';
import type { PlanetAnchor } from '#lib/types/objects.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { AU_KM, JUPITER_RADIUS_KM } from '#lib/math/units.ts';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';
import { durationSymbol, formatPeriod } from '#lib/format/duration.ts';

/** Significant figures of a card, and of a computed or estimated value. */
const ROUNDED = 3;
/** Significant figures of an assumed value. The decimals of a default node mean nothing. */
const ASSUMED = 4;
/** At most this many significant figures of a published value. */
const PUBLISHED_MAX = 9;

export interface PlanetRow {
	label: string;
	value: string;
	/** What this value is: assumed, estimated, computed. */
	note?: string;
	/** What the value comes to against a body or a material that a reader knows. */
	tooltip?: string;
	/** What the quantity is, on the label. */
	definition?: string;
	/** Where the value leads, off the site. */
	href?: string;
	/** The label is a catalogue's name, kept as written. */
	labelIsName?: boolean;
	/** People or places, linked, in place of the value. */
	entities?: EntityRef[];
}

/** What the planet's Wikidata item adds to its catalogues: who found it, a
 *  day where they give a year, and a site where they give none. */
export interface PlanetDiscoveryClaims {
	dates?: string[];
	discoverers?: EntityRef[];
	sites?: EntityRef[];
}

export interface PlanetSection {
	key: string;
	title: string;
	rows: PlanetRow[];
}

const ARCHIVE = 'nasa-exoplanet-archive';
const ARCHIVE_OVERVIEW = 'https://exoplanetarchive.ipac.caltech.edu/overview/';

/** The archive's page of a system, by the name of one of its stars or planets. */
export function archiveOverview(name: string): string {
	return `${ARCHIVE_OVERVIEW}${encodeURIComponent(name)}`;
}

interface Unit {
	unit: string;
	/** Binds to the digits with no space, as degrees do. */
	tight?: boolean;
}

const NO_UNIT: Unit = { unit: '' };

function num(planet: Planet, name: string): number | null {
	const value = planet.values[name];
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function text(planet: Planet, name: string): string | null {
	const value = planet.values[name];
	return typeof value === 'string' && value ? value : null;
}

/** The significant figures a value without errors shows. */
function digitsOf(planet: Planet, name: string): number {
	if (planet.estimated.includes(name) || planet.computed.includes(name)) return ROUNDED;
	return planet.assumed.includes(name) ? ASSUMED : PUBLISHED_MAX;
}

/** A value of the record and its errors, `scale` times the published unit. */
function measured(planet: Planet, name: string, unit: Unit = NO_UNIT, scale = 1): string | null {
	const raw = num(planet, name);
	if (raw === null) return null;
	const up = num(planet, `${name}_error_upper`);
	const low = num(planet, `${name}_error_lower`);
	const digits = digitsOf(planet, name);
	// The catalogue's digits hold in its own unit only.
	const published = scale === 1 ? Math.max(...[raw, up ?? 0, low ?? 0].map(fractionDigits)) : null;
	const out = formatMeasuredQuantity({
		value: raw * scale,
		upperError: up === null ? null : up * scale,
		lowerError: low === null ? null : low * scale,
		unit: unit.unit,
		tight: unit.tight,
		rawValue: raw,
		maxSignificantDigits: digits,
		publishedDecimals: published,
		roundLargeErrors: scale !== 1
	});
	return bounded(planet, name, out);
}

/** An upper ('<') or lower ('>') limit in place of a value. */
function limitOn(side: '<' | '>' | '' | null, out: string): string {
	if (side === '<') return formatBound(out);
	if (side === '>') return formatLowerBound(out);
	return out;
}

function bounded(planet: Planet, name: string, out: string): string {
	const side = (['<', '>'] as const).find((s) => planet.limits.includes(`${name}${s}`)) ?? '';
	return limitOn(side, out);
}

/** The tooltip of a limit is a limit too. */
function boundedTooltip(planet: Planet, name: string, reading: Reading): Reading {
	return { ...reading, tooltip: reading.tooltip && bounded(planet, name, reading.tooltip) };
}

/** The word that says how a value was had, when it was not measured. */
function qualifier(planet: Planet, name: string): string | undefined {
	if (planet.assumed.includes(name)) return m.exoplanet_assumed();
	if (planet.estimated.includes(name)) return m.exoplanet_estimated();
	if (planet.computed.includes(name)) return m.exoplanet_computed();
	return undefined;
}

function row(
	label: string,
	value: string | null,
	extra: Omit<PlanetRow, 'label' | 'value'> = {}
): PlanetRow | null {
	return value ? { label, value, ...extra } : null;
}

/** A row with what its quantity is, on the label. */
function defined(entry: PlanetRow | null, definition: string): PlanetRow | null {
	return entry && { ...entry, definition };
}

/** A value row, with its qualifier. */
function valueRow(
	planet: Planet,
	label: string,
	name: string,
	unit: Unit = NO_UNIT,
	scale = 1
): PlanetRow | null {
	return row(label, measured(planet, name, unit, scale), { note: qualifier(planet, name) });
}

/** The density row, with the material it is nearest. */
function densityRow(planet: Planet, unit: Unit): PlanetRow | null {
	const entry = valueRow(planet, m.exoplanet_row_density(), 'density', unit);
	const density = num(planet, 'density');
	if (!entry || density === null) return entry;
	return {
		...entry,
		...boundedTooltip(planet, 'density', densityReading(density, { text: entry.value }))
	};
}

function rows(entries: (PlanetRow | null)[]): PlanetRow[] {
	return entries.filter((entry): entry is PlanetRow => entry !== null);
}

function units() {
	return {
		degree: { unit: m.symbol_degree(), tight: true },
		au: { unit: formatUnit('astronomical_unit', true) },
		day: { unit: daySymbol() },
		km: { unit: formatUnit('kilometre', true) },
		density: { unit: formatUnit('gram_per_cubic_centimetre', true) }
	} satisfies Record<string, Unit>;
}

function daySymbol(): string {
	return durationSymbol('day');
}

/** A period in days to three figures, as the cards and the planet lists write it. */
export function formatDays(days: number): string {
	return joinParts({ value: sigFigures(days, ROUNDED), unit: daySymbol() });
}

const CLASS_LABELS: Record<string, () => string> = {
	planet: m.exoplanet_class_planet,
	'brown dwarf': m.exoplanet_class_brown_dwarf,
	'sub-brown dwarf': m.exoplanet_class_sub_brown_dwarf
};

const BASIS_LABELS: Record<string, () => string> = {
	'true mass': m.exoplanet_basis_true_mass,
	'minimum mass': m.exoplanet_basis_minimum_mass,
	'estimated mass': m.exoplanet_basis_estimated_mass,
	'no mass': m.exoplanet_basis_no_mass
};

/** A planet's class in words. */
export function planetClassLabel(cls: string | null): string {
	return (cls && CLASS_LABELS[cls]?.()) || (cls ?? '');
}

/** A planet's status as the catalogues give it, in words. */
export function planetStatusLabel(status: string): string {
	if (status === 'confirmed') return m.exoplanet_status_confirmed();
	if (status === 'controversial') return m.exoplanet_status_controversial();
	return status;
}

/** The header badge names the object's class. */
export function planetBadges(planet: Planet): string[] {
	return [planetClassLabel(planet.class)].filter(Boolean);
}

const METHOD_LABELS: Record<string, () => string> = {
	transit: m.exoplanet_method_transit,
	'radial velocity': m.exoplanet_method_radial_velocity,
	imaging: m.exoplanet_method_imaging,
	microlensing: m.exoplanet_method_microlensing,
	timing: m.exoplanet_method_timing,
	astrometry: m.exoplanet_method_astrometry,
	other: m.exoplanet_method_other,
	'transit timing variations': m.exoplanet_method_transit_timing,
	'eclipse timing variations': m.exoplanet_method_eclipse_timing,
	'orbital brightness modulation': m.exoplanet_method_brightness_modulation,
	'pulsar timing': m.exoplanet_method_pulsar_timing,
	'disk kinematics': m.exoplanet_method_disk_kinematics,
	'pulsation timing variations': m.exoplanet_method_pulsation_timing
};

const METHOD_HINTS: Record<string, () => string> = {
	transit: m.exoplanet_method_hint_transit,
	'radial velocity': m.exoplanet_method_hint_radial_velocity,
	imaging: m.exoplanet_method_hint_imaging,
	microlensing: m.exoplanet_method_hint_microlensing,
	timing: m.exoplanet_method_hint_timing,
	astrometry: m.exoplanet_method_hint_astrometry,
	'transit timing variations': m.exoplanet_method_hint_transit_timing,
	'eclipse timing variations': m.exoplanet_method_hint_eclipse_timing,
	'orbital brightness modulation': m.exoplanet_method_hint_brightness_modulation,
	'pulsar timing': m.exoplanet_method_hint_pulsar_timing,
	'disk kinematics': m.exoplanet_method_hint_disk_kinematics,
	'pulsation timing variations': m.exoplanet_method_hint_pulsation_timing
};

/** A discovery method as the catalogues name it, in words. */
export function discoveryMethodLabel(method: string): string {
	return METHOD_LABELS[method.toLowerCase()]?.() ?? method;
}

/** What a discovery method is, for a tooltip; none for "other". */
export function discoveryMethodHint(method: string): string | undefined {
	return METHOD_HINTS[method.toLowerCase()]?.();
}

/** The note on a mass: its kind, when it is not a true mass. */
function massKindNote(planet: Planet): string | undefined {
	const kind = text(planet, 'mass_kind');
	if (kind === 'minimum') return m.exoplanet_mass_minimum();
	if (kind === 'estimate') return m.exoplanet_mass_estimate();
	return undefined;
}

/** A mass in kilograms, from the catalogue's Jupiter masses, with its
 *  comparison in the tooltip. A card rounds it. A row gives its errors. */
function planetMass(planet: Planet, card = false): Reading | null {
	const raw = num(planet, 'mass');
	if (raw === null) return null;
	const kg = raw * JUPITER_MASS_KG;
	const error = (side: 'upper' | 'lower') => {
		const value = num(planet, `mass_error_${side}`);
		return value === null ? null : value * JUPITER_MASS_KG;
	};
	const [upperError, lowerError] = [error('upper'), error('lower')];
	const text = card
		? undefined
		: formatMeasuredMass({
				value: kg,
				upperError,
				lowerError,
				rawValue: raw,
				maxSignificantDigits: digitsOf(planet, 'mass'),
				roundLargeErrors: true
			});
	const reading = massReading(kg, { text, upperError, lowerError });
	return boundedTooltip(planet, 'mass', {
		...reading,
		value: bounded(planet, 'mass', reading.value)
	});
}

/** The starlight on the planet in W/m², from the catalogue's multiples of
 *  Earth's, and what it is against Earth's. */
function insolationRow(planet: Planet): PlanetRow | null {
	const raw = num(planet, 'insolation');
	if (raw === null) return null;
	const { unit, wm2 } = irradianceUnit(raw * EARTH_IRRADIANCE_W_M2);
	const comparison = earthRatio(raw, {
		upperError: num(planet, 'insolation_error_upper'),
		lowerError: num(planet, 'insolation_error_lower')
	});
	return row(
		m.exoplanet_row_insolation(),
		measured(planet, 'insolation', { unit }, EARTH_IRRADIANCE_W_M2 / wm2),
		{
			note: qualifier(planet, 'insolation'),
			tooltip: comparison ? bounded(planet, 'insolation', comparison) : undefined,
			definition: m.tooltip_insolation()
		}
	);
}

/** A diameter in km, as the Solar System's sizes read, at the figures the
 *  catalogue gives in Jupiter radii. */
function planetDiameter(planet: Planet, digits?: number): Reading | null {
	const raw = num(planet, 'radius');
	if (raw === null) return null;
	const unit = units().km;
	const km = raw * 2 * JUPITER_RADIUS_KM;
	const text =
		digits === undefined
			? measured(planet, 'radius', unit, 2 * JUPITER_RADIUS_KM)!
			: bounded(planet, 'radius', joinParts({ value: sigFigures(km, digits), ...unit }));
	return boundedTooltip(planet, 'radius', diameterReading(km, { text, planet: true }));
}

/** Ramanujan's ellipse circumference, as a ratio to its semi-major axis. */
function ellipseCircumferenceRatio(eccentricity: number): number {
	const minorRatio = Math.sqrt(1 - eccentricity ** 2);
	const h = ((1 - minorRatio) / (1 + minorRatio)) ** 2;
	return Math.PI * (1 + minorRatio) * (1 + (3 * h) / (10 + Math.sqrt(4 - 3 * h)));
}

/** How the mean orbital speed goes with each value it comes from. */
const SPEED_GROWS_WITH: [name: string, grows: boolean][] = [
	['semi_major_axis', true],
	['period', false],
	['eccentricity', false]
];

/** The side a limit on a value the speed comes from bounds the speed on: '<'
 *  at most, '>' at least, '' none. Null where two limits pull opposite ways. */
function speedBound(planet: Planet): '<' | '>' | '' | null {
	const sides = new Set<'<' | '>'>();
	for (const [name, grows] of SPEED_GROWS_WITH) {
		for (const side of ['<', '>'] as const) {
			if (planet.limits.includes(`${name}${side}`)) sides.add(grows === (side === '<') ? '<' : '>');
		}
	}
	if (sides.size > 1) return null;
	return [...sides][0] ?? '';
}

/** The three most useful available facts. */
export function planetStats(planet: Planet): Stat[][] {
	const u = units();
	const mass = planetMass(planet, true);
	const diameter = planetDiameter(planet, ROUNDED);
	const period = num(planet, 'period');
	const a = num(planet, 'semi_major_axis');
	const eccentricity = num(planet, 'eccentricity');
	const speedSide = speedBound(planet);
	const orbitalSpeed =
		speedSide !== null &&
		period !== null &&
		period > 0 &&
		a !== null &&
		a > 0 &&
		eccentricity !== null &&
		eccentricity >= 0 &&
		eccentricity < 1
			? (ellipseCircumferenceRatio(eccentricity) * a * AU_KM) / (period * SECONDS_PER_DAY)
			: null;
	const preferred: (Stat | null)[] = [
		diameter
			? { label: m.diameter(), ...diameter, note: qualifier(planet, 'radius') }
			: mass
				? { label: m.exoplanet_mass(), ...mass, note: massKindNote(planet) }
				: null,
		orbitalSpeed !== null
			? {
					label: m.exoplanet_mean_orbital_speed(),
					value: limitOn(
						speedSide,
						joinParts({
							value: sigFigures(orbitalSpeed, ROUNDED),
							unit: formatUnit('kilometre_per_second', true)
						})
					),
					tooltip: m.tooltip_mean_orbital_speed()
				}
			: null,
		planet.status && planet.status !== 'confirmed'
			? { label: m.exoplanet_row_status(), value: planetStatusLabel(planet.status) }
			: null,
		a !== null
			? {
					label: m.exoplanet_stat_distance(),
					value: bounded(
						planet,
						'semi_major_axis',
						joinParts({ value: sigFigures(a, ROUNDED), ...u.au })
					),
					note: qualifier(planet, 'semi_major_axis'),
					tooltip: m.tooltip_semi_major_axis()
				}
			: null
	];
	const fallback: (Stat | null)[] = [
		planet.class
			? {
					label: m.exoplanet_row_class(),
					value: planetClassLabel(planet.class),
					note: planet.class_basis
						? (BASIS_LABELS[planet.class_basis]?.() ?? planet.class_basis)
						: undefined
				}
			: null,
		period !== null
			? {
					label: m.orbital_period(),
					value: bounded(planet, 'period', formatPeriod(period)),
					note: qualifier(planet, 'period'),
					tooltip: m.tooltip_orbital_period()
				}
			: null
	];
	const cards = [...preferred, ...fallback]
		.filter((card): card is Stat => card !== null)
		.slice(0, 3);
	return cards.length ? [cards] : [];
}

/** "2457897.9 ± 0.3": a time as the catalogue gives it. Its date goes in the
 *  tooltip. */
function julian(planet: Planet, name: string, note?: string): Omit<PlanetRow, 'label'> | null {
	const jd = num(planet, name);
	if (jd === null) return null;
	const up = num(planet, `${name}_error_upper`);
	const low = num(planet, `${name}_error_lower`);
	return { ...formatJulianDay(jd, Math.max(up ?? 0, low ?? 0)), note };
}

/** A Julian day at its published digits, as a value and its calendar date. */
export function formatJulianDay(jd: number, error = 0): { value: string; tooltip: string } {
	const published = Math.max(fractionDigits(jd), fractionDigits(error));
	const decimals = error > 0 ? Math.min(errorDecimals(error), published) : published;
	const format = (v: number) =>
		new Intl.NumberFormat(getLocale(), {
			minimumFractionDigits: decimals,
			maximumFractionDigits: decimals,
			useGrouping: false
		}).format(v);
	const value = error > 0 ? `${format(jd)} ±\u00a0${format(error)}` : format(jd);
	return { value: ltrIsolate(value), tooltip: formatJulianDate(jd) };
}

function timeRow(label: string, time: Omit<PlanetRow, 'label'> | null): PlanetRow | null {
	return time ? { label, ...time } : null;
}

/** A temperature (K) and the span of its errors, in the app's unit. */
function temperature(planet: Planet, name: string): string | null {
	const kelvin = num(planet, name);
	if (kelvin === null) return null;
	const value = formatTemperature({ value: kelvin, unit: 'kelvin' });
	const up = num(planet, `${name}_error_upper`);
	const low = num(planet, `${name}_error_lower`);
	if (!(up && up > 0) || !(low && low > 0)) return bounded(planet, name, value);
	const lowK = { value: kelvin - low, unit: 'kelvin' };
	const highK = { value: kelvin + up, unit: 'kelvin' };
	return bounded(planet, name, ltrIsolate(`${value} (${formatTemperatureRange(lowK, highK)})`));
}

const SUBSCRIPTS = '₀₁₂₃₄₅₆₇₈₉';

/** A formula with its counts set low: "H2O" reads "H₂O". */
function formula(molecule: string): string {
	return molecule.replace(/[0-9]/g, (d) => SUBSCRIPTS[Number(d)]);
}

function list(items: string[]): string | null {
	if (items.length === 0) return null;
	return new Intl.ListFormat(getLocale(), { type: 'conjunction' }).format(items);
}

/** A catalogue's name of the planet, or an id that names nothing for a reader. */
function catalogueRow(planet: Planet, catalogue: string, label: string): PlanetRow | null {
	const id = planet.cross_ids.find((x) => x.catalogue === catalogue)?.catalogue_id;
	if (!id) return null;
	return { label, value: id, labelIsName: true };
}

/** Catalogue identifiers shown with the object's other links. */
export function planetIdentifiers(planet: Planet): PlanetRow[] {
	// The archive's internal id is a number such as `3.11922`; its overview
	// page takes the published designation instead.
	const archive = planet.cross_ids.some((x) => x.catalogue === ARCHIVE) ? planet.designation : null;
	return rows([
		planet.name_source === 'iau-nameexoworlds' ? row(m.star_xid_iau(), planet.name) : null,
		row(m.exoplanet_row_designation(), planet.designation),
		archive
			? {
					label: starSourceName(ARCHIVE),
					value: archive,
					href: archiveOverview(archive),
					labelIsName: true
				}
			: null,
		catalogueRow(planet, 'exoplanet-eu', starSourceName('exoplanet-eu')),
		catalogueRow(planet, 'open-exoplanet-catalogue', starSourceName('open-exoplanet-catalogue'))
	]);
}

/** Names not already shown as the planet's name or an identifier. */
export function planetAliases(planet: Planet): string[] {
	const shown = new Set([
		planet.name,
		localName(planet),
		planet.designation,
		...planet.cross_ids.map((x) => x.catalogue_id)
	]);
	return planet.aliases.filter((alias) => !shown.has(alias));
}

/** The sections of rows, in panel order; an empty section is left out. */
export function planetSections(
	anchor: PlanetAnchor,
	claims: PlanetDiscoveryClaims = {}
): PlanetSection[] {
	const { planet } = anchor;
	const u = units();

	// TODO: Revisit time systems and map-fit caveats when the export owns their presentation.
	const orbit = rows([
		defined(valueRow(planet, m.orbital_period(), 'period', u.day), m.tooltip_orbital_period()),
		valueRow(planet, m.eccentricity(), 'eccentricity'),
		valueRow(planet, m.inclination(), 'inclination', u.degree),
		defined(
			valueRow(planet, m.semi_major_axis(), 'semi_major_axis', u.au),
			m.tooltip_semi_major_axis()
		),
		valueRow(planet, m.exoplanet_row_omega(), 'omega', u.degree),
		valueRow(planet, m.exoplanet_row_node(), 'node', u.degree),
		valueRow(planet, m.exoplanet_row_node_inclination(), 'node_inclination', u.degree),
		timeRow(
			m.exoplanet_row_periastron_time(),
			julian(planet, 'periastron_time', qualifier(planet, 'periastron_time'))
		),
		timeRow(m.exoplanet_row_transit_time(), julian(planet, 'transit_time'))
	]);

	const mass = planetMass(planet);
	const diameter = planetDiameter(planet);
	const physical = rows([
		mass ? { label: m.exoplanet_mass(), ...mass, note: massKindNote(planet) } : null,
		num(planet, 'mass') === null && planet.mass_ratio !== null
			? row(m.exoplanet_row_mass_ratio(), scientificNotation(planet.mass_ratio, 2))
			: null,
		diameter ? { label: m.diameter(), ...diameter, note: qualifier(planet, 'radius') } : null,
		densityRow(planet, u.density),
		row(m.exoplanet_row_equilibrium_temperature(), temperature(planet, 'equilibrium_temperature'), {
			note: qualifier(planet, 'equilibrium_temperature')
		}),
		insolationRow(planet)
	]);

	const molecules = planet.values.molecules;
	const atmosphere = rows([
		row(m.exoplanet_row_molecules(), Array.isArray(molecules) ? list(molecules.map(formula)) : null)
	]);

	const method = text(planet, 'discovery_method');
	const year = num(planet, 'discovery_year');
	const dates = claims.dates ?? [];
	const date = year === null ? earliestDate(dates) : sameYearDate(year, dates);
	const discoverers = claims.discoverers ?? [];
	const facility = text(planet, 'discovery_facility');
	const sites = facility ? [] : (claims.sites ?? []);
	const linked = (label: string, entities: EntityRef[]): PlanetRow | null =>
		entities.length > 0 ? { label, value: '', entities } : null;
	const discovery = rows([
		row(m.discovery_method(), method && discoveryMethodLabel(method)),
		date
			? {
					label: parseIsoDate(date)?.month
						? m.exoplanet_row_discovery_date()
						: m.exoplanet_row_discovery_year(),
					value: formatIsoDate(date)
				}
			: null,
		linked(discoverers.length > 1 ? m.discoverers() : m.discoverer(), discoverers),
		row(m.exoplanet_row_discovery_facility(), facility),
		linked(m.exoplanet_row_discovery_facility(), sites)
	]);

	return [
		{ key: 'physical', title: m.exoplanet_section_physical(), rows: physical },
		{ key: 'atmosphere', title: m.atmosphere(), rows: atmosphere },
		{ key: 'orbit', title: m.orbital_elements(), rows: orbit },
		{ key: 'discovery', title: m.discovery(), rows: discovery }
	].filter((section) => section.rows.length > 0);
}
