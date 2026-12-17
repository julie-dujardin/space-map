/**
 * The values of a compact object from the tables of its catalogues: the
 * Pulsar timing row of a pulsar, the White-dwarf fit row of a white dwarf,
 * the Black-hole mass row of a galaxy's central black hole and the ULX row of
 * a ULX candidate (`docs/export-format/extrasolar.md`, tables 7, 9, 11 and 12).
 */

import * as m from '#lib/paraglide/messages.js';
import { adoptedDistance } from '#lib/fetch/extrasolar/galaxies.ts';
import {
	BLACK_HOLE_MASS_SLUG,
	ULX_SLUG,
	WHITE_DWARF_FIT_SLUG,
	type ExtrasolarRecord,
	type TableRow
} from '#lib/fetch/extrasolar/lookup.ts';
import { citations, type SystemCitation } from '#lib/fetch/extrasolar/systems.ts';
import { formatJulianDate } from '#lib/format/date.ts';
import { SOLAR_MASS_KG } from '#lib/format/mass.ts';
import { convertTemperature } from '#lib/format/temperature.ts';
import { boundErrors, formatDeclination, formatRightAscension } from '#lib/format/star.ts';
import { type NeutronStar, type NeutronStarField } from '#lib/scene/black-hole/compact.ts';
import { SPEED_OF_LIGHT_KM_S } from '#lib/math/units.ts';
import {
	formatCatalogueQuantity,
	formatMeasuredQuantity,
	formatSpan,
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
	solarMassReading,
	starTemperatureReading,
	type Reading
} from '#lib/format/readings.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { distanceCard, distanceRows, lengthReading, positionRows } from '../galaxy/place-rows';
import { formatPeriod } from '#lib/format/duration.ts';
import {
	distanceReason,
	float32Value,
	gravityRow,
	rows,
	spectralType,
	withAccuracy,
	type StarRowEntry,
	type StarSection
} from './star-rows';
import { classRow } from './system-rows';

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

export function spinRate(period: number): string | undefined {
	if (period <= 0) return undefined;
	const rate = SPIN_RATES.find(([seconds]) => seconds >= period);
	return rate && rate[1]({ value: sigFigures(rate[0] / period, DERIVED_FIGURES) });
}

/** The rotation period in the column `name` of `row`, in ms under a second,
 *  with its turns a second. */
function periodRow(row: TableRow, name: string): StarRowEntry | null {
	const period = row.number(name);
	if (period === null) return null;
	const error = float32Value(row.number(`${name}_error`));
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

/** A companion's mass in solar masses. Under a tenth of the Sun's, the
 *  tooltip also reads it against Jupiter or Earth. */
function companionMassRow(timing: TableRow): StarRowEntry | null {
	const mass = float32Value(timing.number('companion_mass'));
	if (mass === null) return null;
	const against = mass < SUN_RUNG ? massReading(mass * SOLAR_MASS_KG).tooltip : undefined;
	return {
		label: m.pulsar_row_companion_mass(),
		...solarMassReading({ value: mass }),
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

/** The papers of the spin that `pulsarRows` shows from the X-ray binary row
 *  `binary`. */
export function spinCitations(timing: TableRow | null, binary: TableRow | null): SystemCitation[] {
	if (timing || !binary || binary.number('spin_period') === null) return [];
	return citations(binary, 'spin_period_reference');
}

/** The rows of a Pulsar timing row: the spin and the dispersion measure, and
 *  the orbit of a binary pulsar. With no timing row, the spin of the pulsar
 *  of the X-ray binary row `binary`. Empty for neither. */
export function pulsarRows(
	timing: TableRow | null,
	binary: TableRow | null = null
): {
	timing: StarRowEntry[];
	orbit: StarRowEntry[];
} {
	if (!timing) return { timing: rows([binary && periodRow(binary, 'spin_period')]), orbit: [] };
	return {
		timing: rows([
			periodRow(timing, 'period'),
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

/** Each `mass_method` of a central black hole. */
const HOLE_METHODS: Record<string, () => string> = {
	orbits: m.hole_method_orbits,
	maser: m.hole_method_maser,
	shadow: m.hole_method_shadow,
	'stellar dynamics': m.hole_method_stellar_dynamics,
	'gas dynamics': m.hole_method_gas_dynamics,
	reverberation: m.hole_method_reverberation
};

/** Figures to which two masses or two distances must agree to be the same. */
const SAME_FIGURES = 3;

/** The Black-hole mass row of a galaxy's central black hole; null for any
 *  other record. */
export function centralHoleRow(record: ExtrasolarRecord): TableRow | null {
	return record.home === BLACK_HOLE_MASS_SLUG
		? (record.rows.get(BLACK_HOLE_MASS_SLUG) ?? null)
		: null;
}

function holeMass(
	hole: TableRow,
	prefix = ''
): { value: number; lower: number | null; upper: number | null } | null {
	const value = float32Value(hole.number(`${prefix}mass`));
	if (value === null) return null;
	const bound = (name: string) => float32Value(hole.number(`${prefix}mass_${name}`));
	return { value, lower: bound('lower'), upper: bound('upper') };
}

/** The paper's distance, where it or the paper's mass differs from the
 *  adopted one. The tooltip tells whether the mass is the paper's or is
 *  scaled to the host's distance; if scaled, it gives the paper's mass. */
function paperDistanceRow(hole: TableRow): StarRowEntry | null {
	const paper = hole.number('paper_distance');
	const adopted = hole.number('adopted_distance');
	const mass = holeMass(hole, 'paper_');
	if (paper === null || !(paper > 0) || mass === null || adopted === null) return null;
	const shown = holeMass(hole)?.value;
	const same = (a: number | undefined, b: number) =>
		a !== undefined && sigFigures(a, SAME_FIGURES) === sigFigures(b, SAME_FIGURES);
	if (same(paper, adopted) && same(shown, mass.value)) return null;
	// The export copies `paper_mass` where it does not scale it.
	return {
		label: m.hole_row_paper_distance(),
		value: lengthReading(paper).value,
		tooltip:
			shown === mass.value
				? m.tooltip_hole_paper_distance_kept()
				: m.tooltip_hole_paper_distance({ mass: solarMassReading(mass).value })
	};
}

/** The cards of a galaxy's central black hole: its mass and its distance. */
export function centralHoleStats(hole: TableRow): Stat[][] {
	const mass = holeMass(hole);
	const cards = [
		mass && {
			label: m.star_stat_mass(),
			...solarMassReading({ value: mass.value }, { card: true })
		},
		distanceCard(adoptedDistance(hole))
	].filter((card): card is Stat => card !== null);
	return cards.length ? [cards] : [];
}

/** The sections of a galaxy's central black hole: its class and what it
 *  rests on, its host's distance, its mass with the method of the mass, and
 *  its place. */
export function centralHoleSections(record: ExtrasolarRecord, hole: TableRow): StarSection[] {
	const mass = holeMass(hole);
	const method = hole.text('mass_method');
	return [
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([classRow(record.metadata.class, hole.text('class_basis'), 'central')])
		},
		{
			key: 'distance',
			title: m.star_stat_distance(),
			rows: rows(distanceRows(adoptedDistance(hole), null, null))
		},
		{
			key: 'mass',
			title: m.star_stat_mass(),
			rows: rows([
				mass && { label: m.star_stat_mass(), ...solarMassReading(mass) },
				method
					? { label: m.hole_row_mass_method(), value: HOLE_METHODS[method]?.() ?? method }
					: null,
				paperDistanceRow(hole)
			])
		},
		{
			key: 'position',
			title: m.star_section_position(),
			rows: rows(positionRows(hole.number('ra'), hole.number('dec')))
		}
	].filter((section) => section.rows.length > 0);
}

/** The ULX row of a ULX candidate; null for any other record. */
export function ulxCandidateRow(record: ExtrasolarRecord): TableRow | null {
	return record.home === ULX_SLUG ? (record.rows.get(ULX_SLUG) ?? null) : null;
}

/** One of Walton's three catalogues: the key of its peak luminosity and flux
 *  columns, the column of its designation, and its band in keV. */
interface UlxCatalogue {
	key: string;
	label: () => string;
	designation: string;
	band: [low: number, high: number];
}

/** In the order of Walton's position priority. */
const ULX_CATALOGUES: UlxCatalogue[] = [
	{ key: 'csc2', label: m.star_xid_csc2, designation: 'csc2_name', band: [0.5, 7] },
	{ key: '4xmm', label: m.star_xid_4xmm, designation: 'xmm_name', band: [0.2, 12] },
	{ key: '2sxps', label: m.star_xid_2sxps, designation: 'swift_name', band: [0.3, 10] }
];

/** Each `position_catalogue`, by the key of its catalogue. */
const POSITION_CATALOGUES: Record<string, string> = {
	csc2: 'csc2',
	'4xmm-dr10': '4xmm',
	'2sxps': '2sxps'
};

/** The designation columns of the ULX row, with their labels. */
export const ULX_DESIGNATIONS: [column: string, label: () => string][] = ULX_CATALOGUES.map((c) => [
	c.designation,
	c.label
]);

function band({ band: [low, high] }: UlxCatalogue): string {
	const unit = m.symbol_kiloelectronvolt();
	return formatSpan({ value: sigFigures(low), unit }, { value: sigFigures(high), unit });
}

/** A catalogue's peak luminosity, erg/s, at the paper's distance. */
interface UlxPeak {
	catalogue: UlxCatalogue;
	erg: number;
}

function ulxPeaks(ulx: TableRow): UlxPeak[] {
	return ULX_CATALOGUES.flatMap((catalogue) => {
		const erg = ulx.number(`peak_luminosity_${catalogue.key}`);
		return erg !== null && erg > 0 ? [{ catalogue, erg }] : [];
	});
}

/** The paper's luminosity in W, at the paper's distance. */
function peakWatts(erg: number): number {
	return erg / ERG_PER_JOULE;
}

/** What each code of a match between two catalogues says. 0, one source, is
 *  no flag. */
const MATCH_CODES: Record<number, () => string> = {
	1: m.ulx_match_best,
	2: m.ulx_match_unclear,
	3: m.ulx_match_blend
};

const MATCHES: [column: string, pair: () => string][] = [
	['swift_xmm_match', m.ulx_match_swift_xmm],
	['swift_chandra_match', m.ulx_match_swift_chandra],
	['xmm_chandra_match', m.ulx_match_xmm_chandra]
];

/** The earlier ULX catalogues of Walton's FLAG columns. */
const ARCHIVAL: Record<string, () => string> = {
	CP02: m.ulx_archival_cp02,
	S04: m.ulx_archival_s04,
	LB05: m.ulx_archival_lb05,
	LM05: m.ulx_archival_lm05,
	L11: m.ulx_archival_l11,
	S11: m.ulx_archival_s11,
	W11: m.ulx_archival_w11,
	G16: m.ulx_archival_g16,
	E19: m.ulx_archival_e19,
	B19: m.ulx_archival_b19,
	K20: m.ulx_archival_k20,
	I21: m.ulx_archival_i21
};

function archivalCatalogues(ulx: TableRow): string[] {
	if (!ulx.has('archival_catalogues')) return [];
	const span = ulx.container.list('archival_catalogues').items(ulx.row);
	if (!span) return [];
	const codes = ulx.container.dict('archival_catalogues.item');
	const out: string[] = [];
	for (let i = span[0]; i < span[1]; i++) {
		const code = codes.get(i);
		if (code) out.push(ARCHIVAL[code]?.() ?? code);
	}
	return out;
}

function luminosityRows(peaks: UlxPeak[]): StarRowEntry[] {
	return peaks.map(({ catalogue, erg }) => ({
		label: catalogue.label(),
		labelIsName: true,
		...luminosityReading(peakWatts(erg)),
		note: band(catalogue)
	}));
}

/** The figures of Walton's fluxes, given as E10.3. */
const FLUX_FIGURES = 4;

/** Each catalogue's measured peak flux, W/m². */
function fluxRows(ulx: TableRow): StarRowEntry[] {
	return ULX_CATALOGUES.flatMap((catalogue) => {
		const flux = ulx.number(`peak_flux_${catalogue.key}`);
		if (flux === null || !(flux > 0)) return [];
		return [
			{
				label: catalogue.label(),
				labelIsName: true,
				value: formatMeasuredQuantity({
					value: flux,
					unit: m.symbol_watt_per_square_metre(),
					power: powerOfTen(flux, FLUX_FIGURES),
					maxSignificantDigits: FLUX_FIGURES
				}),
				note: band(catalogue)
			}
		];
	});
}

/** The rows of the paper's flags: how many missions saw the source over the
 *  ULX limit, its first detection, the matches between catalogues that are
 *  not one source, and the ULX catalogues before it. */
function detectionRows(ulx: TableRow): StarRowEntry[] {
	const missions = ulx.number('ulx_missions');
	const first = ulx.number('first_detection');
	const archival = archivalCatalogues(ulx);
	return rows([
		missions === null
			? null
			: {
					label: m.ulx_row_missions(),
					definition: m.tooltip_ulx_missions(),
					value: m.ulx_missions_value({ count: missions, total: ULX_CATALOGUES.length })
				},
		first === null
			? null
			: { label: m.ulx_row_first_detection(), value: formatJulianDate(first + MJD_ZERO) },
		...MATCHES.map(([column, pair]) => {
			const words = MATCH_CODES[ulx.number(column) ?? 0];
			return words ? { label: pair(), value: words() } : null;
		}),
		archival.length > 0
			? {
					label: m.ulx_row_archival(),
					definition: m.tooltip_ulx_archival(),
					value: archival.join(', ')
				}
			: null
	]);
}

/** The JD of MJD 0. */
const MJD_ZERO = 2_400_000.5;

/** The sections of a ULX row that hold its X-ray values: the peak luminosity
 *  and the peak flux of each catalogue, and the paper's flags. An X-ray
 *  binary that is a ULX shows these with its own sections. */
export function ulxXRaySections(ulx: TableRow): StarSection[] {
	const peaks = ulxPeaks(ulx);
	return [
		{ key: 'ulx-luminosity', title: m.ulx_section_luminosity(), rows: luminosityRows(peaks) },
		{ key: 'ulx-flux', title: m.ulx_section_flux(), rows: fluxRows(ulx) },
		{ key: 'ulx-detection', title: m.ulx_section_detection(), rows: detectionRows(ulx) }
	].filter((section) => section.rows.length > 0);
}

/** `sections` with the X-ray values of the ULX row of an object whose home is
 *  another table, an X-ray binary or a star that Walton et al. list, before
 *  its place. */
export function withUlxSections(record: ExtrasolarRecord, sections: StarSection[]): StarSection[] {
	const ulx = record.home === ULX_SLUG ? undefined : record.rows.get(ULX_SLUG);
	if (!ulx) return sections;
	const at = sections.findIndex(({ key }) => key === 'position');
	return sections.toSpliced(at < 0 ? sections.length : at, 0, ...ulxXRaySections(ulx));
}

/** The paper's distance, where it differs from the adopted one: the
 *  luminosities are at that distance. */
function ulxPaperDistanceRow(ulx: TableRow): StarRowEntry | null {
	const paper = ulx.number('paper_distance');
	const adopted = ulx.number('adopted_distance');
	if (paper === null || !(paper > 0) || adopted === null) return null;
	if (sigFigures(paper, SAME_FIGURES) === sigFigures(adopted, SAME_FIGURES)) return null;
	return {
		label: m.hole_row_paper_distance(),
		value: lengthReading(paper).value,
		tooltip: m.tooltip_ulx_paper_distance()
	};
}

/** Where the paper places the candidate: the position of its best catalogue,
 *  with its error. */
function ulxPositionRows(ulx: TableRow): StarRowEntry[] {
	const ra = ulx.number('ra');
	const dec = ulx.number('dec');
	if (ra === null || dec === null) return [];
	const error = float32Value(ulx.number('position_error'));
	const mas = error === null ? null : error * 1000;
	const key = POSITION_CATALOGUES[ulx.text('position_catalogue') ?? ''];
	const catalogue = ULX_CATALOGUES.find((c) => c.key === key);
	return rows([
		{ label: m.star_row_ra(), value: formatRightAscension(ra, dec, mas) },
		{ label: m.star_row_dec(), value: formatDeclination(dec, mas) },
		error === null
			? null
			: {
					label: m.ulx_row_position_error(),
					definition: m.tooltip_ulx_position_error(),
					value: joinParts({
						value: sigFigures(error, 2),
						unit: m.symbol_arcsecond(),
						tight: true
					})
				},
		catalogue ? { label: m.ulx_row_position_catalogue(), value: catalogue.label() } : null
	]);
}

/** The cards of a ULX candidate: its highest peak luminosity, its host's
 *  distance and the low accuracy of that distance. */
export function ulxStats(ulx: TableRow): Stat[][] {
	const peak = ulxPeaks(ulx).reduce<UlxPeak | null>((a, b) => (a && a.erg >= b.erg ? a : b), null);
	const adopted = adoptedDistance(ulx);
	const card = distanceCard(adopted);
	const cards = withAccuracy(
		[
			peak && {
				label: m.ulx_stat_peak_luminosity(),
				...luminosityReading(peakWatts(peak.erg))
			},
			card
		],
		{ card, reason: distanceReason(adopted?.method ?? null) }
	);
	return cards.length ? [cards] : [];
}

/** The sections of a ULX candidate: its class, its X-ray values, its host's
 *  distance and its place. */
export function ulxSections(record: ExtrasolarRecord, ulx: TableRow): StarSection[] {
	return [
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([classRow(record.metadata.class, ulx.text('class_basis'), 'ulx')])
		},
		...ulxXRaySections(ulx),
		{
			key: 'distance',
			title: m.star_stat_distance(),
			rows: rows([...distanceRows(adoptedDistance(ulx), null, null), ulxPaperDistanceRow(ulx)])
		},
		{ key: 'position', title: m.star_section_position(), rows: ulxPositionRows(ulx) }
	].filter((section) => section.rows.length > 0);
}

/** How a neutron star's value of `field` was had, as a note: assumed for a
 *  mass that a rule fills, estimated for a temperature from the star's age. */
function neutronNote(star: NeutronStar, field: NeutronStarField): string | undefined {
	if (field === 'mass' && star.massAssumed) return m.exoplanet_assumed();
	return field === 'surface_temperature' && star.estimated ? m.exoplanet_estimated() : undefined;
}

/** The errors of a measured value from the bounds on the star's Pulsar
 *  timing row. */
function timingErrors(
	star: NeutronStar,
	column: string,
	value: number
): { upperError: number; lowerError: number } | null {
	const { timing } = star;
	if (!timing || timing.number(column) === null) return null;
	return boundErrors(value, timing.number(`${column}_lower`), timing.number(`${column}_upper`));
}

function neutronMass(star: NeutronStar): Reading {
	const errors = star.massRow === 'timing' ? timingErrors(star, 'mass', star.mass) : null;
	return massReading(star.mass * SOLAR_MASS_KG, {
		upperError: errors && errors.upperError * SOLAR_MASS_KG,
		lowerError: errors && errors.lowerError * SOLAR_MASS_KG
	});
}

function neutronTemperature(star: NeutronStar): Reading {
	const errors = timingErrors(star, 'surface_temperature', star.kelvin);
	const tooltip = star.estimated ? m.ns_temperature_age() : m.ns_temperature_seen();
	if (!errors) return { ...starTemperatureReading(star.kelvin), tooltip };
	// The reader's unit, as `starTemperatureReading` gives it with no bounds.
	const seen = (kelvin: number) => convertTemperature({ value: kelvin, unit: 'kelvin' });
	const { value, unit } = seen(star.kelvin);
	return {
		value: formatMeasuredQuantity({
			value,
			upperError: seen(star.kelvin + errors.upperError).value - value,
			lowerError: value - seen(star.kelvin - errors.lowerError).value,
			unit: formatUnit(unit, true),
			roundLargeErrors: true
		}),
		tooltip
	};
}

/** The cards of a neutron star: its mass and its surface temperature, each
 *  unless it is the class default. */
export function neutronStarStats(star: NeutronStar): Stat[] {
	const shown = (field: NeutronStarField) => !star.defaults.includes(field);
	const stats: Stat[] = [];
	if (shown('mass')) {
		stats.push({
			label: m.star_stat_mass(),
			...neutronMass(star),
			note: neutronNote(star, 'mass')
		});
	}
	if (shown('surface_temperature')) {
		stats.push({
			label: m.star_stat_temperature(),
			...neutronTemperature(star),
			note: neutronNote(star, 'surface_temperature')
		});
	}
	return stats;
}

/** The papers of the values of `neutronStarSections` that its Pulsar timing
 *  row gives. A held star's mass on its System row has its own. */
export function neutronStarCitations(star: NeutronStar | undefined): SystemCitation[] {
	const timing = star?.timing;
	if (!timing) return [];
	const fields: NeutronStarField[] = ['mass', 'radius', 'surface_temperature'];
	return fields
		.filter((field) => !star.defaults.includes(field))
		.filter((field) => field !== 'mass' || star.massRow === 'timing')
		.flatMap((field) => citations(timing, `${field}_reference`));
}

/** The section of a neutron star's mass, radius and surface temperature,
 *  each unless it is the class default. Empty for no star or no value.
 *  `mass` replaces the star's own mass row, null for none. */
export function neutronStarSections(
	star: NeutronStar | undefined,
	mass?: StarRowEntry | null
): StarSection[] {
	if (!star) return [];
	const shown = (field: NeutronStarField) => !star.defaults.includes(field);
	const radiusErrors = timingErrors(star, 'radius', star.radiusKm);
	const km = formatUnit('kilometre', true);
	const own = shown('mass')
		? { label: m.star_stat_mass(), ...neutronMass(star), note: neutronNote(star, 'mass') }
		: null;
	const found = rows([
		mass === undefined ? own : mass,
		shown('radius')
			? {
					label: m.ns_row_radius(),
					value: radiusErrors
						? formatMeasuredQuantity({ value: star.radiusKm, ...radiusErrors, unit: km })
						: joinParts({ value: sigFigures(star.radiusKm), unit: km })
				}
			: null,
		shown('surface_temperature')
			? {
					label: m.temperature_of_surface(),
					...neutronTemperature(star),
					note: neutronNote(star, 'surface_temperature')
				}
			: null
	]);
	return found.length
		? [{ key: 'neutron-star', title: m.star_class_neutron_star(), rows: found }]
		: [];
}
