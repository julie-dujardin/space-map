/**
 * The values of a compact object from the tables of its catalogues: the
 * Pulsar timing row of a pulsar and the White-dwarf fit row of a white dwarf
 * (`docs/export-format/extrasolar.md`, tables 7 and 9).
 */

import * as m from '#lib/paraglide/messages.js';
import {
	WHITE_DWARF_FIT_SLUG,
	type ExtrasolarRecord,
	type TableRow
} from '#lib/fetch/extrasolar/lookup.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { SOLAR_MASS_KG } from '#lib/format/mass.ts';
import { SPEED_OF_LIGHT_KM_S } from '#lib/math/units.ts';
import {
	formatCatalogueQuantity,
	formatMeasuredQuantity,
	formatUnit,
	joinParts,
	powerOfTen,
	sigFigures
} from '#lib/format/quantities.ts';
import {
	distanceKmReading,
	fieldReading,
	luminosityReading,
	massReading,
	starTemperatureReading
} from '#lib/format/readings.ts';
import { formatPeriod } from '../planet/planet-rows';
import {
	float32Value,
	gravityRow,
	rows,
	spectralType,
	type StarRowEntry,
	type StarSection
} from './star-rows';

/** Figures of a timing value at most. ATNF gives some periods to 17. */
const TIMING_FIGURES = 10;
/** Fraction digits that `formatMeasuredQuantity` shows at most. */
const MAX_DECIMALS = 8;
/** Figures of a binary period, which ATNF gives to about ten. */
const PERIOD_FIGURES = 8;
/** Figures of a projected semi-major axis, a float32. */
const AXIS_FIGURES = 7;
/** Figures of a value that a formula derives from others. */
const DERIVED_FIGURES = 3;
/** erg/s in one W. */
const ERG_PER_JOULE = 1e7;
/** G in one T. */
const GAUSS_PER_TESLA = 1e4;
/** Solar masses from which a mass comparison reads against the Sun. */
const SUN_RUNG = 0.1;

/** A timing value with its error, at most {@link TIMING_FIGURES} figures. An
 *  error finer than that is left off. `power` as for `formatMeasuredQuantity`. */
function timingValue(value: number, error: number | null, unit: string, power?: number): string {
	const scale = 10 ** -(power ?? 0);
	const last = error !== null && error > 0 ? Math.floor(Math.log10(error * scale)) - 1 : null;
	const figures = last === null ? Infinity : Math.floor(Math.log10(Math.abs(value * scale))) - last;
	const shown = last !== null && figures < TIMING_FIGURES && -last <= MAX_DECIMALS ? error : null;
	return formatMeasuredQuantity({
		value,
		upperError: shown,
		lowerError: shown,
		unit,
		power,
		maxSignificantDigits: TIMING_FIGURES
	});
}

/** How often a period comes round, a second, a minute or an hour: whichever
 *  unit gives at least one turn. */
const SPIN_RATES: [seconds: number, words: (inputs: { value: string }) => string][] = [
	[1, m.pulsar_spin_per_second],
	[60, m.pulsar_spin_per_minute],
	[3600, m.pulsar_spin_per_hour]
];

function spinRate(period: number): string | undefined {
	if (period <= 0) return undefined;
	const rate = SPIN_RATES.find(([seconds]) => seconds >= period);
	return rate && rate[1]({ value: sigFigures(rate[0] / period, DERIVED_FIGURES) });
}

/** A rotation period, in ms under a second, with its turns a second. */
function periodRow(timing: TableRow): StarRowEntry | null {
	const period = timing.number('period');
	if (period === null) return null;
	const error = float32Value(timing.number('period_error'));
	const ms = period < 1;
	const scale = ms ? 1000 : 1;
	return {
		label: m.rotation_period(),
		definition: m.tooltip_rotation_period(),
		value: timingValue(
			period * scale,
			error === null ? null : error * scale,
			ms ? m.symbol_millisecond() : m.symbol_second()
		),
		tooltip: spinRate(period)
	};
}

function periodDerivativeRow(timing: TableRow): StarRowEntry | null {
	const pdot = float32Value(timing.number('period_derivative'));
	if (pdot === null || pdot === 0) return null;
	const error = float32Value(timing.number('period_derivative_error'));
	return {
		label: m.pulsar_row_period_derivative(),
		definition: m.tooltip_pulsar_period_derivative(),
		value: timingValue(pdot, error, '', powerOfTen(pdot, DERIVED_FIGURES))
	};
}

/** The units of an age in years, largest first. */
const AGE_UNITS: [years: number, unit: () => string][] = [
	[1e9, m.symbol_gigaannum],
	[1e6, m.symbol_megaannum],
	[1e3, m.symbol_kiloannum],
	[1, m.symbol_annum]
];

function characteristicAgeRow(timing: TableRow): StarRowEntry | null {
	const years = timing.number('age');
	if (years === null || !(years > 0)) return null;
	// Round before the unit is chosen, so that 999.6 Ma shows as 1 Ga.
	const rounded = Number(years.toPrecision(DERIVED_FIGURES));
	const [scale, unit] = AGE_UNITS.find(([from]) => rounded >= from) ?? AGE_UNITS.at(-1)!;
	return {
		label: m.pulsar_row_characteristic_age(),
		definition: m.tooltip_pulsar_characteristic_age(),
		value: joinParts({ value: sigFigures(rounded / scale, DERIVED_FIGURES), unit: unit() })
	};
}

function magneticFieldRow(timing: TableRow): StarRowEntry | null {
	const gauss = timing.number('b_surface');
	if (gauss === null || !(gauss > 0)) return null;
	const tesla = gauss / GAUSS_PER_TESLA;
	return {
		label: m.pulsar_row_magnetic_field(),
		definition: m.tooltip_pulsar_magnetic_field(),
		value: formatMeasuredQuantity({
			value: tesla,
			unit: m.symbol_tesla(),
			power: powerOfTen(tesla, DERIVED_FIGURES),
			maxSignificantDigits: DERIVED_FIGURES
		}),
		tooltip: fieldReading({ value: tesla }).tooltip
	};
}

function spinDownRow(timing: TableRow): StarRowEntry | null {
	const edot = timing.number('edot');
	if (edot === null || !(edot > 0)) return null;
	return {
		label: m.pulsar_row_spin_down(),
		definition: m.tooltip_pulsar_spin_down(),
		...luminosityReading(edot / ERG_PER_JOULE)
	};
}

function dispersionRow(timing: TableRow): StarRowEntry | null {
	const dm = float32Value(timing.number('dm'));
	if (dm === null) return null;
	const error = float32Value(timing.number('dm_error'));
	return {
		label: m.pulsar_row_dm(),
		definition: m.tooltip_pulsar_dm(),
		value: formatCatalogueQuantity(dm, error, error, m.symbol_dispersion_measure())
	};
}

/** The companions of ATNF's `BINCOMP` codes. */
const COMPANIONS: Record<string, () => string> = {
	He: m.pulsar_companion_he,
	CO: m.pulsar_companion_co,
	NS: m.star_class_neutron_star,
	MS: m.pulsar_companion_ms,
	UL: m.pulsar_companion_ul
};

/** What the companion is, where every code of `companion_type` says the same
 *  with certainty. A code carries its reference in brackets ("He[why+25]"),
 *  and an uncertain one ends in "(?)". */
function companionRow(timing: TableRow): StarRowEntry | null {
	const type = timing.text('companion_type');
	if (!type) return null;
	const codes = new Set(type.replace(/\[[^\]]*\]/g, '').split(','));
	const [code] = codes;
	const label = codes.size === 1 ? COMPANIONS[code] : undefined;
	return label ? { label: m.pulsar_row_companion(), value: label() } : null;
}

/** A companion's mass in solar masses. Under a tenth of the Sun's, which
 *  the value's unit already says, the tooltip reads it against Jupiter or
 *  Earth. */
function companionMassRow(timing: TableRow): StarRowEntry | null {
	const mass = float32Value(timing.number('companion_mass'));
	if (mass === null) return null;
	const value = ltrIsolate(`${sigFigures(mass, DERIVED_FIGURES)}\u00a0${m.symbol_solar_mass()}`);
	const against =
		mass < SUN_RUNG ? massReading(mass * SOLAR_MASS_KG, { text: value }).tooltip : undefined;
	return {
		label: m.pulsar_row_companion_mass(),
		value,
		tooltip: [m.pulsar_companion_mass_median(), against].filter(Boolean).join(' — ')
	};
}

/** The orbit of a binary pulsar, as its timing gives it. */
function binaryRows(timing: TableRow): StarRowEntry[] {
	const period = timing.number('binary_period');
	const axis = float32Value(timing.number('projected_semi_major_axis'));
	const eccentricity = float32Value(timing.number('eccentricity'));
	return rows([
		period === null
			? null
			: { label: m.orbital_period(), value: formatPeriod(period, PERIOD_FIGURES) },
		axis === null
			? null
			: {
					label: m.pulsar_row_projected_axis(),
					definition: m.tooltip_pulsar_projected_axis(),
					...distanceKmReading(
						axis * SPEED_OF_LIGHT_KM_S,
						formatMeasuredQuantity({
							value: axis,
							unit: m.symbol_light_second(),
							maxSignificantDigits: AXIS_FIGURES
						})
					)
				},
		eccentricity === null
			? null
			: { label: m.eccentricity(), value: sigFigures(eccentricity, DERIVED_FIGURES) },
		companionMassRow(timing),
		companionRow(timing)
	]);
}

/** The rows of a Pulsar timing row: the spin and the dispersion measure, and
 *  the orbit of a binary pulsar. Empty for no row. */
export function pulsarRows(timing: TableRow | null): {
	timing: StarRowEntry[];
	orbit: StarRowEntry[];
} {
	if (!timing) return { timing: [], orbit: [] };
	return {
		timing: rows([
			periodRow(timing),
			periodDerivativeRow(timing),
			characteristicAgeRow(timing),
			magneticFieldRow(timing),
			spinDownRow(timing),
			dispersionRow(timing)
		]),
		orbit: binaryRows(timing)
	};
}

type Atmosphere = 'h' | 'he';

/** The atmosphere that the spectral class of a white dwarf shows: hydrogen
 *  for DA, helium for DB, DO, DC, DQ and DZ. The letter after the D is the
 *  main one ("DAB", "hotDQ"). Null for a class that shows neither. */
function classAtmosphere(cls: string | null): Atmosphere | null {
	const letter = cls?.match(/D([A-Z])/)?.[1];
	if (letter === 'A') return 'h';
	return letter !== undefined && 'BOCQZ'.includes(letter) ? 'he' : null;
}

const ATMOSPHERES: Record<Atmosphere, { value: () => string; title: () => string }> = {
	h: { value: m.wd_atmosphere_h, title: m.wd_section_fit_h },
	he: { value: m.wd_atmosphere_he, title: m.wd_section_fit_he }
};

/** The Teff, gravity and mass of the fit of a White-dwarf fit row with one
 *  atmosphere. */
function fitRows(fit: TableRow, atmosphere: Atmosphere): StarRowEntry[] {
	const value = (name: string) => float32Value(fit.number(`${name}_${atmosphere}`));
	const error = (name: string) => float32Value(fit.number(`${name}_${atmosphere}_error`));
	const [teff, teffError] = [value('teff'), error('teff')];
	const [logg, loggError] = [value('logg'), error('logg')];
	const [mass, massError] = [value('mass'), error('mass')];
	const kg = mass === null ? null : mass * SOLAR_MASS_KG;
	const kgError = massError === null ? null : massError * SOLAR_MASS_KG;
	return rows([
		teff === null
			? null
			: {
					label: m.star_stat_temperature(),
					...starTemperatureReading(teff),
					value: formatMeasuredQuantity({
						value: teff,
						upperError: teffError,
						lowerError: teffError,
						unit: formatUnit('kelvin', true),
						roundLargeErrors: true
					})
				},
		logg === null
			? null
			: gravityRow(
					logg,
					loggError === null ? null : logg - loggError,
					loggError === null ? null : logg + loggError
				),
		kg === null
			? null
			: {
					label: m.star_stat_mass(),
					...massReading(kg, {
						upperError: kgError,
						lowerError: kgError,
						text: formatMeasuredQuantity({
							value: kg,
							upperError: kgError,
							lowerError: kgError,
							unit: formatUnit('kilogram', true),
							power: powerOfTen(kg, DERIVED_FIGURES),
							maxSignificantDigits: DERIVED_FIGURES
						})
					})
				}
	]);
}

/** Whether the spectral class says no more than the MK spectral type: "DA"
 *  of "DA2.5". The type of a white dwarf is its class with a temperature
 *  index. */
function inType(cls: string, type: string | null): boolean {
	return type?.startsWith(cls) ?? false;
}

/** The values of a record's White-dwarf fit row: its spectral class, for the
 *  Classification section, where the spectral type does not already show it,
 *  and the sections of its two fits. The fit that its spectral class gives
 *  comes first, else the one with a hydrogen atmosphere, which most white
 *  dwarfs have. */
export function whiteDwarfRows(record: ExtrasolarRecord): {
	classification: StarRowEntry[];
	sections: StarSection[];
} {
	const fit = record.rows.get(WHITE_DWARF_FIT_SLUG);
	if (!fit) return { classification: [], sections: [] };
	const cls = fit.text('spectral_class');
	const fromClass = classAtmosphere(cls);
	const applied = fromClass ?? 'h';
	const other = applied === 'h' ? 'he' : 'h';
	const reason =
		cls === null || fromClass === null
			? m.wd_atmosphere_default()
			: fromClass === 'h'
				? m.wd_atmosphere_class_h({ class: cls })
				: m.wd_atmosphere_class_he({ class: cls });
	const appliedRows = fitRows(fit, applied);
	const machine = fit.text('spectral_class_source') === 'vincent-2024';
	return {
		classification: rows([
			cls === null || inType(cls, record.metadata.spectralType)
				? null
				: {
						label: m.star_row_spectral_class(),
						value: spectralType(cls)!,
						tooltip: machine ? m.wd_class_machine_learning() : undefined
					}
		]),
		sections: [
			{
				key: 'white-dwarf-fit',
				title: m.wd_section_fit(),
				rows:
					appliedRows.length > 0
						? [
								{
									label: m.atmosphere(),
									value: ATMOSPHERES[applied].value(),
									tooltip: reason
								},
								...appliedRows
							]
						: []
			},
			{ key: 'white-dwarf-fit-other', title: ATMOSPHERES[other].title(), rows: fitRows(fit, other) }
		]
	};
}
