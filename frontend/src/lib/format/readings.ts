/**
 * One reading per kind of measurement: the value that a row or a card shows,
 * and its tooltip. Panels take both from here, so a value of a kind always
 * has the tooltip of its kind.
 *
 * A row builder that writes the figure itself, at the decimals of its source
 * or with its bounds, gives it as `text`. The reading then adds the tooltip.
 * A `card` reading gives short units and one tooltip.
 */

import * as m from '#lib/paraglide/messages.js';
import { SUN_TEFF } from '#lib/constants.ts';
import type { AtmospherePressure, Measurement } from '#lib/fetch/objects/object-data.ts';
import { fieldParts, fieldStrengthNote, headline, measurement } from './activity';
import { formedAgo } from './age';
import { ltrIsolate } from './bidi';
import { densityComparison } from './density';
import { formatCompactKm } from './distance';
import { accelMs2, formatGees, formatMs2, gravityLevelTooltip } from './gravity';
import { formatLuminosity, luminosityComparison, SUN_WORDS } from './light';
import { formatMass, massComparison, massKg, sizeComparison, type Subject } from './mass';
import { formatEarthRatio, formatPressure, pressureLevelTooltip } from './pressure';
import {
	compactParts,
	compactRounds,
	earthRatio,
	earthRatioSpan,
	formatAtLeast,
	formatBound,
	formatCompactNumber,
	formatMultiple,
	formatNumber,
	formatQuantity,
	formatSpan,
	isolatedQuantity,
	quantityParts,
	type MultipleWords
} from './quantities';
import { formatTemperature } from './temperature';

export interface Reading {
	value: string;
	/** What the value comes to: against a body a reader knows, or in other units. */
	tooltip?: string;
	/** What the quantity is, for the label of a row. */
	definition?: string;
}

interface Written {
	/** The value as the caller writes it. */
	text?: string;
}

interface Card {
	card?: boolean;
}

interface Errors {
	upperError?: number | null;
	lowerError?: number | null;
}

/** A value, a lower limit or a range, as a galaxy's facts give them. */
interface Bounds {
	value?: number;
	lower?: number | null;
	upper?: number | null;
}

/** A card has one tooltip. The definition goes first in it. */
function onCard(reading: Reading, card: boolean | undefined): Reading {
	if (!card || !reading.definition) return reading;
	const tooltip = [reading.definition, reading.tooltip].filter(Boolean).join(' — ');
	return { value: reading.value, tooltip };
}

/** Convert a distance to kilometres in the tooltip so the value can keep its catalogue unit. */
export function distanceKmReading(km: number, text: string): Reading {
	return { value: text, tooltip: formatCompactKm(km) };
}

/** A diameter in km against the Sun, Jupiter, Earth or the Moon, other than
 *  `self`. A `planet` never reads against the Sun. `compact` writes a star's
 *  millions of km short. */
export function diameterReading(
	km: number,
	{
		text,
		card,
		compact,
		planet,
		self
	}: Written & Card & Subject & { compact?: boolean; planet?: boolean } = {}
): Reading {
	const value =
		text ??
		(compact ? formatCompactKm(km) : formatQuantity({ value: km, unit: 'kilometre' }, card));
	return { value, tooltip: sizeComparison(km / 2, { planet, self }) };
}

/** A length past the bodies of `diameterReading`, in light years, with no
 *  comparison. `figures` writes the figure and its bounds in a unit. The
 *  tooltip spells the unit where the value gives its symbol. `ly` is the
 *  figure as `figures` writes it, and sets the plural of the spelled unit. */
export function lightYearsReading(ly: number, figures: (unit: string) => string): Reading {
	const value = figures(m.symbol_light_year());
	const spelled = figures(m.spelled_light_years({ count: ly }));
	return { value, tooltip: spelled === value ? undefined : spelled };
}

/** A mass in kilograms against the Sun, Jupiter, Earth or the Moon, other
 *  than `self`. An exported mass in a unit with no factor keeps its unit and
 *  has no tooltip. */
export function massReading(
	mass: number | { value: number; unit: string },
	{ text, upperError = null, lowerError = null, self }: Written & Errors & Subject = {}
): Reading {
	if (typeof mass !== 'number') {
		const kg = massKg(mass);
		if (kg === null) return { value: text ?? formatQuantity(mass) };
		return massReading(kg, { text, upperError, lowerError, self });
	}
	return {
		value: text ?? formatMass(mass),
		tooltip: massComparison(mass, upperError, lowerError, { self })
	};
}

/** A mass in solar masses, or a range or a limit of it, as a multiple of the
 *  Sun's: "1.08 (0.94–1.28) trillion times the Sun". Errors show at the
 *  decimals of their source, where both bounds do. `words` read another
 *  quantity in solar masses, such as a rate. A `card` value is short,
 *  "4.3M× Sun", with the words in its tooltip. */
export function solarMassReading(
	{ value, lower, upper }: Bounds,
	{ words = SUN_WORDS, card = false }: { words?: MultipleWords } & Card = {}
): Reading {
	if (value !== undefined) {
		const bounded = lower != null && upper != null;
		const full = formatMultiple(value, {
			words,
			published: true,
			upperError: bounded ? upper - value : null,
			lowerError: bounded ? value - lower : null
		});
		const short = card ? formatMultiple(value, { words, card, published: true }) : full;
		return { value: short, tooltip: short === full ? undefined : full };
	}
	if (lower != null && upper != null) return { value: earthRatioSpan(lower, upper, { words }) };
	if (lower != null) return { value: formatAtLeast(formatMultiple(lower, { words })) };
	return { value: formatBound(formatMultiple(upper!, { words })) };
}

const DENSITY_UNIT = 'gram_per_cubic_centimetre';

/** A density in g/cm³, or a range of them, against the nearest material a
 *  reader knows. */
export function densityReading(
	gcm3: number | readonly [number, number],
	{ text, card }: Written & Card = {}
): Reading {
	const parts = (value: number) => quantityParts({ value, unit: DENSITY_UNIT }, card);
	const value =
		text ??
		(typeof gcm3 === 'number'
			? isolatedQuantity(parts(gcm3))
			: formatSpan(parts(gcm3[0]), parts(gcm3[1])));
	return { value, tooltip: densityComparison(gcm3) };
}

/** A luminosity in watts against the Sun's. */
export function luminosityReading(
	watts: number,
	{ text, upperError = null, lowerError = null }: Written & Errors = {}
): Reading {
	return {
		value: text ?? formatLuminosity(watts),
		tooltip: luminosityComparison(watts, upperError, lowerError)
	};
}

/** An age in Ga, and when the object formed. `figures` writes the age and its
 *  bounds in a unit. A `galaxy` takes its own words, for grammatical gender. */
export function ageReading(
	figures: (unit: string) => string,
	{ galaxy }: { galaxy?: boolean } = {}
): Reading {
	return { value: figures(m.symbol_gigaannum()), tooltip: formedAgo(figures(''), { galaxy }) };
}

const SUN_TEMPERATURE = { times: m.sun_temperature_times, percent: m.sun_temperature_percent };

/** A star's effective temperature against the Sun's, as a ratio of kelvin.
 *  Other temperatures have no tooltip. */
export function starTemperatureReading(k: number): Reading {
	return {
		value: formatTemperature({ value: k, unit: 'kelvin' }),
		tooltip: earthRatio(k / SUN_TEFF, { words: SUN_TEMPERATURE }) ?? undefined
	};
}

/** A gravity in gees, with m/s² in the tooltip. The definition says the level
 *  it is quoted at. A published unit with no factor keeps its unit. */
export function gravityReading(
	accel: number | { value: number; unit: string },
	level: string | undefined,
	{ text, card }: Written & Card = {}
): Reading {
	const definition = gravityLevelTooltip(level);
	if (typeof accel !== 'number') {
		const ms2 = accelMs2(accel);
		if (ms2 === null) return onCard({ value: formatQuantity(accel), definition }, card);
		return gravityReading(ms2, level, { text, card });
	}
	const value = ltrIsolate(text ?? formatGees(accel));
	return onCard({ value, tooltip: ltrIsolate(formatMs2(accel)), definition }, card);
}

/** A pressure against Earth's at sea level. The definition says the level it
 *  is quoted at. */
export function pressureReading(pressure: AtmospherePressure, { card }: Card = {}): Reading {
	const sign = pressure.qualifier === 'upper_limit' ? '<' : '≈';
	return onCard(
		{
			value: ltrIsolate(`${sign} ${formatPressure(pressure.pa)}`),
			tooltip: formatEarthRatio(pressure.pa) ?? undefined,
			definition: pressureLevelTooltip(pressure.level)
		},
		card
	);
}

/** A surface magnetic field against Earth's. A card leaves out the published
 *  width, and its tooltip gives the full reading. */
export function fieldReading(field: Measurement, { card }: Card = {}): Reading {
	const full = measurement(field, fieldParts);
	const value = card ? headline(field, fieldParts) : full;
	const tooltip = [full === value ? null : full, fieldStrengthNote(field)].filter(Boolean);
	return onCard(
		{
			value,
			tooltip: tooltip.length ? tooltip.join(' — ') : undefined,
			definition: m.tooltip_magnetic_field_strength()
		},
		card
	);
}

/** Counts from here are too long to write out. */
export const COMPACT_COUNT = 1e6;

/** A count, compact from a million. The tooltip spells out the scale word,
 *  and gives the exact count where the compact form rounds it. A locale that
 *  writes the word in full on the value (ja "1.81億") gets only the count. */
export function countReading(n: number): Reading {
	if (n < COMPACT_COUNT) return { value: formatNumber(n) };
	const exact = compactRounds(n) ? formatNumber(n) : undefined;
	const spelled = isolatedQuantity(compactParts(n, { long: true }));
	const value = formatCompactNumber(n);
	if (spelled === isolatedQuantity(compactParts(n))) return { value, tooltip: exact };
	return { value, tooltip: exact ? `${spelled} — ${exact}` : spelled };
}
