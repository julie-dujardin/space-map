/**
 * The rows that a galaxy, a star cluster and a group of galaxies share: where
 * the object is, how far, and how that distance was found.
 */

import * as m from '#lib/paraglide/messages.js';
import type { Measured } from '#lib/fetch/extrasolar/clusters.ts';
import type { AdoptedDistance, Redshift } from '#lib/fetch/extrasolar/galaxies.ts';
import { ageParts, spellAge } from '#lib/format/age.ts';
import {
	formatMeasuredQuantity,
	isolatedQuantity,
	powerOfTen,
	scientificNotation,
	sigFigures
} from '#lib/format/quantities.ts';
import { lightYearsReading, solarMassReading, type Reading } from '#lib/format/readings.ts';
import { formatDeclination, formatRightAscension } from '#lib/format/star.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { PC_LY, type StarRowEntry } from '../star/star-rows';

/** Each method that a distance column or `adopted_method` names. */
const METHODS: Record<string, () => string> = {
	trgb: m.galaxy_method_trgb,
	cepheid: m.galaxy_method_cepheid,
	maser: m.galaxy_method_maser,
	sbf: m.galaxy_method_sbf,
	'sn-ia': m.galaxy_method_sn_ia,
	'sn-ii': m.galaxy_method_sn_ii,
	supernova: m.galaxy_method_supernova,
	'tully-fisher': m.galaxy_method_tully_fisher,
	'baryonic-tully-fisher': m.galaxy_method_baryonic_tully_fisher,
	'fundamental-plane': m.galaxy_method_fundamental_plane,
	'brightest-stars': m.galaxy_method_brightest_stars,
	'numerical-action': m.galaxy_method_numerical_action,
	measured: m.galaxy_method_measured,
	group: m.galaxy_method_group,
	'group-redshift': m.galaxy_method_group_redshift,
	redshift: m.galaxy_method_redshift,
	host: m.galaxy_method_host,
	galaxy: m.galaxy_method_host,
	members: m.galaxy_method_members,
	'rr-lyrae': m.galaxy_method_rr_lyrae,
	'eclipsing-binary': m.galaxy_method_eclipsing_binary,
	'horizontal-branch': m.galaxy_method_horizontal_branch,
	cmd: m.galaxy_method_cmd,
	geometric: m.galaxy_method_geometric,
	membership: m.galaxy_method_membership,
	pnlf: m.galaxy_method_pnlf,
	texture: m.galaxy_method_texture,
	spectroscopic: m.galaxy_method_spectroscopic,
	'primary-average': m.galaxy_method_primary_average,
	'secondary-average': m.galaxy_method_secondary_average,
	median: m.galaxy_method_median,
	dynamical: m.galaxy_method_dynamical,
	parallax: m.galaxy_method_parallax,
	'kinematic-model': m.galaxy_method_kinematic_model,
	isochrone: m.galaxy_method_isochrone,
	'sed-fitting': m.galaxy_method_sed_fitting
};

/** A method in words; a method with no words keeps its name. */
export function methodLabel(method: string): string {
	return METHODS[method]?.() ?? method;
}

/** Light years past these read in millions and billions of them. */
const LY_SCALES = [
	{ per: 1e9, unit: m.symbol_billion_light_years, spelled: m.spelled_billion_light_years },
	{ per: 1e6, unit: m.symbol_million_light_years, spelled: m.spelled_million_light_years }
];

/** "2.54 ± 0.11 Mly", spelled out in the tooltip. A length under a million
 *  light years reads in light years. */
export function lengthReading(pc: number, errorPc: number | null = null): Reading {
	const ly = pc * PC_LY;
	const shown = Number(ly.toPrecision(3));
	const scale = LY_SCALES.find(({ per }) => shown >= per);
	const per = scale?.per ?? 1;
	const write = (unit: string) =>
		errorPc !== null && errorPc > 0
			? formatMeasuredQuantity({
					value: ly / per,
					upperError: (errorPc * PC_LY) / per,
					lowerError: (errorPc * PC_LY) / per,
					unit,
					roundLargeErrors: true
				})
			: isolatedQuantity({ value: sigFigures(ly / per), unit });
	if (!scale) return lightYearsReading(shown, write);
	return { value: write(scale.unit()), tooltip: scale.spelled({ value: write('') }) };
}

/** The rows of a distance that the export adopts, and what it means for the
 *  light: its method, the light-travel time and the redshift. */
export function distanceRows(
	adopted: AdoptedDistance | null,
	lightTravelTime: number | null,
	redshift: Redshift | null
): (StarRowEntry | null)[] {
	return [
		adopted && { label: m.star_row_distance(), ...lengthReading(adopted.pc, adopted.error) },
		adopted?.method
			? { label: m.galaxy_row_distance_method(), value: methodLabel(adopted.method) }
			: null,
		lightTravelTime !== null && lightTravelTime > 0
			? {
					label: m.galaxy_row_light_travel_time(),
					definition: m.tooltip_light_travel_time(),
					value: isolatedQuantity(ageParts(lightTravelTime)),
					tooltip: spellAge({ value: lightTravelTime })
				}
			: null,
		redshift && redshiftRow(redshift)
	];
}

const FRAMES: Record<string, () => string> = {
	cmb: m.galaxy_redshift_cmb,
	heliocentric: m.galaxy_redshift_heliocentric
};

function redshiftRow({ z, error, frame }: Redshift): StarRowEntry {
	return {
		label: m.galaxy_row_redshift(),
		value: formatMeasuredQuantity({
			value: z,
			upperError: error,
			lowerError: error,
			maxSignificantDigits: 4
		}),
		note: frame ? FRAMES[frame]?.() : undefined
	};
}

/** A card holds two figures of a power of ten: "1.3×10¹⁴ M☉" fits a third of
 *  the drawer, where three do not. */
export const CARD_FIGURES = 2;

/** The distance card. */
export function distanceCard(adopted: AdoptedDistance | null): Stat | null {
	return adopted && { label: m.star_stat_distance(), ...lengthReading(adopted.pc) };
}

/** Right ascension and declination of a centre. */
export function positionRows(ra: number | null, dec: number | null): (StarRowEntry | null)[] {
	if (ra === null || dec === null) return [];
	return [
		{ label: m.star_row_ra(), value: formatRightAscension(ra, dec, null) },
		{ label: m.star_row_dec(), value: formatDeclination(dec, null) }
	];
}

/** A value with its error at the decimals of the error, else at `decimals`. */
export function measuredValue(value: Measured, unit = '', decimals = 2): string {
	return formatMeasuredQuantity({
		value: value.value,
		upperError: value.error,
		lowerError: value.error,
		unit,
		fixedDecimals: decimals
	});
}

/** Magnitudes read to the hundredth, as a star's do. */
const MAGNITUDE_DECIMALS = 2;

/** A magnitude, or a difference of two such as a distance modulus, to the
 *  hundredth. Its error shows where it is at least half of that digit. */
export function magnitudeValue(value: number, error: number | null): string {
	const shown = error !== null && error >= 0.5 * 10 ** -MAGNITUDE_DECIMALS ? error : null;
	return formatMeasuredQuantity({
		value,
		upperError: shown,
		lowerError: shown,
		fixedDecimals: MAGNITUDE_DECIMALS,
		publishedDecimals: MAGNITUDE_DECIMALS
	});
}

/** Masses from here up read as multiples of a power of ten. */
const POWER_MASS = 1e4;

/** Solar masses, with bounds where the source gives them, against the Sun.
 *  Without bounds, a power of ten takes `figures` significant figures. */
export function solarMassValue(
	value: number,
	lower: number | null,
	upper: number | null,
	figures = 3
): Reading {
	const unit = m.symbol_solar_mass();
	const power = value >= POWER_MASS ? powerOfTen(value, 3) : undefined;
	const text =
		lower === null || upper === null
			? isolatedQuantity({
					value: power === undefined ? sigFigures(value) : scientificNotation(value, figures),
					unit
				})
			: formatMeasuredQuantity({
					value,
					upperError: upper - value,
					lowerError: value - lower,
					unit,
					power
				});
	return solarMassReading(text, { value, lower, upper });
}
