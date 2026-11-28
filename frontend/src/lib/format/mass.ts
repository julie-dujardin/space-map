import * as m from '#lib/paraglide/messages.js';
import { EARTH_ID, SUN_ID } from '#lib/constants.ts';
import {
	EARTH_RADIUS_KM,
	JUPITER_RADIUS_KM,
	MOON_RADIUS_KM,
	SOLAR_RADIUS_KM
} from '#lib/math/units.ts';
import {
	atParity,
	earthRatio,
	formatMeasuredQuantity,
	formatSpan,
	formatUnit,
	isolatedQuantity,
	powerOfTen,
	type RatioWords,
	scientificParts,
	type MeasuredQuantity
} from './quantities';

/** So a body's mass can be read against the one anyone has a feel for. */
export const EARTH_MASS_KG = 5.9722e24;
/** IAU nominal Jupiter and solar masses (2015 Resolution B3 GM over G). */
export const JUPITER_MASS_KG = 1.89813e27;
export const SOLAR_MASS_KG = 1.98841e30;
/** Earth over the Moon's mass ratio from the IAU 2009 System of Astronomical
 *  Constants (Luzum et al. 2011). */
export const MOON_MASS_KG = EARTH_MASS_KG / 81.3005678;

// The SI gram prefixes on the backend's mass ladder (export/quantities.py).
const MASS_UNITS: { unit: string; kg: number }[] = [
	{ unit: 'ronnagram', kg: 1e24 },
	{ unit: 'yottagram', kg: 1e21 },
	{ unit: 'zettagram', kg: 1e18 },
	{ unit: 'exagram', kg: 1e15 },
	{ unit: 'petagram', kg: 1e12 },
	{ unit: 'teragram', kg: 1e9 },
	{ unit: 'tonne', kg: 1e3 },
	{ unit: 'kilogram', kg: 1 },
	{ unit: 'gram', kg: 1e-3 }
];

/** The astronomical masses that deployed exports still hold a few values in. */
const EXPORTED_UNITS = [
	{ unit: 'jupiter_mass', kg: JUPITER_MASS_KG },
	{ unit: 'earth_mass', kg: EARTH_MASS_KG },
	...MASS_UNITS
];

/** Back to kilograms from whatever unit the source published — the export picks
 *  a unit per body off the same ladder, so neighbours arrive incomparable. */
export function massKg(q: { value: number; unit: string }): number | null {
	const u = EXPORTED_UNITS.find((x) => x.unit === q.unit);
	return u ? q.value * u.kg : null;
}

/**
 * Every body on one unit, in the notation the field quotes mass in.
 *
 * A ladder of prefixed grams reads Earth "5.97 Rg" and Phobos "10.7 Eg", two
 * scales a reader has to convert between. Kilograms and an exponent are the
 * same shape for all of them.
 */
function massParts(kg: number) {
	return scientificParts(kg, formatUnit('kilogram', true));
}

export function formatMass(kg: number): string {
	return isolatedQuantity(massParts(kg));
}

export function formatMassRange(loKg: number, hiKg: number): string {
	return formatSpan(massParts(loKg), massParts(hiKg));
}

/** A mass and its errors, all in kilograms, on the value's power of ten. */
export function formatMeasuredMass(q: Omit<MeasuredQuantity, 'unit' | 'power' | 'tight'>): string {
	return formatMeasuredQuantity({
		...q,
		unit: formatUnit('kilogram', true),
		power: powerOfTen(q.value, 3)
	});
}

/** A body a figure is read against, and the share of it from which the
 *  figure says something about the body. */
interface Rung extends RatioWords {
	/** The object id of the body. */
	id: string;
	ref: number;
	floor: number;
	/** Takes only figures under the floor of the rung above. */
	under?: boolean;
}

/** The body a figure is of, so that it is not read against itself. */
export interface Subject {
	/** Its object id. */
	self?: string;
}

/** The first rung of a ladder, largest first, whose floor a figure reaches.
 *  At parity or on the body itself the next rung down gives the comparison,
 *  so Jupiter reads "318× Earth". The Moon is an `under` rung, so Earth has
 *  none. */
function rungFor(figure: number, ladder: readonly Rung[], self?: string): Rung | undefined {
	return ladder.find((rung, i) => {
		const ratio = figure / rung.ref;
		if (ratio < rung.floor || atParity(ratio) || rung.id === self) return false;
		const above = ladder[i - 1];
		return !rung.under || figure / above.ref < above.floor;
	});
}

const MOON_ID = 'naif-301';
const JUPITER_ID = 'naif-599';

const MOON_SIZE: Rung = {
	id: MOON_ID,
	ref: MOON_RADIUS_KM,
	floor: 0.01,
	times: m.moon_times,
	percent: m.moon_percent,
	under: true
};

/** The radii a planet's is read against. Radii span less than masses, so the
 *  Jupiter floor is higher. The Moon holds down to a body 35 km across. */
const PLANET_SIZES: readonly Rung[] = [
	{
		id: JUPITER_ID,
		ref: JUPITER_RADIUS_KM,
		floor: 0.5,
		times: m.jupiter_times,
		percent: m.jupiter_percent
	},
	{
		id: EARTH_ID,
		ref: EARTH_RADIUS_KM,
		floor: 0.1,
		times: m.earth_times,
		percent: m.earth_percent
	},
	MOON_SIZE
];

/** The radii a star's is read against. A white dwarf reads against Earth. */
const SIZES: readonly Rung[] = [
	{ id: SUN_ID, ref: SOLAR_RADIUS_KM, floor: 0.1, times: m.sun_times, percent: m.sun_percent },
	...PLANET_SIZES
];

/** What a radius comes to against the Sun, Jupiter, Earth or the Moon. A
 *  `planet` never reads against the Sun. A ratio of radii is the ratio of the
 *  diameters too. */
export function sizeComparison(
	radiusKm: number,
	{ planet = false, self }: { planet?: boolean } & Subject = {}
): string | undefined {
	const rung = rungFor(radiusKm, planet ? PLANET_SIZES : SIZES, self);
	return rung && (earthRatio(radiusKm / rung.ref, { words: rung }) ?? undefined);
}

/** The masses a body's is read against. The Moon holds down to a
 *  ten-thousandth, which includes Saturn's rings. */
const MASSES: readonly Rung[] = [
	{ id: SUN_ID, ref: SOLAR_MASS_KG, floor: 0.1, times: m.sun_times, percent: m.sun_percent },
	{
		id: JUPITER_ID,
		ref: JUPITER_MASS_KG,
		floor: 0.1,
		times: m.jupiter_times,
		percent: m.jupiter_percent
	},
	{ id: EARTH_ID, ref: EARTH_MASS_KG, floor: 0.01, times: m.earth_times, percent: m.earth_percent },
	{
		id: MOON_ID,
		ref: MOON_MASS_KG,
		floor: 1e-4,
		times: m.moon_times,
		percent: m.moon_percent,
		under: true
	}
];

/** What a mass comes to against the Sun, Jupiter, Earth or the Moon, with its
 *  errors. Undefined under a ten-thousandth of the Moon's. */
export function massComparison(
	kg: number,
	upperError: number | null = null,
	lowerError: number | null = null,
	{ self }: Subject = {}
): string | undefined {
	const rung = rungFor(kg, MASSES, self);
	if (!rung) return undefined;
	return (
		earthRatio(kg / rung.ref, {
			words: rung,
			upperError: upperError && upperError / rung.ref,
			lowerError: lowerError && lowerError / rung.ref
		}) ?? undefined
	);
}
