/**
 * The panel of a galaxy. It shows the Redshift row, the facts of the object
 * entry, the families of the galaxy that have no page, and what the catalogue
 * holds of the galaxy. The sources footer lists the works behind the values.
 * A value that the export works out, or that Galaxy Zoo DESI predicts, is
 * marked as an estimate. The galaxy of the Sun has no adopted distance, so its
 * rows give the distance to its centre.
 */

import * as m from '#lib/paraglide/messages.js';
import type {
	BoundedValue,
	CatalogueCounts,
	DiameterDefinition,
	GalaxyGroup,
	GalaxyRow,
	KindFlag
} from '#lib/fetch/extrasolar/galaxies.ts';
import {
	CAT_PLANETARY_SYSTEMS,
	CAT_SOLAR_SYSTEM,
	CAT_STARS,
	CAT_STAR_SYSTEMS
} from '#lib/fetch/groups/registry.ts';
import type {
	EntityRef,
	GalaxyFact,
	GlobalObjectData,
	ValueReference
} from '#lib/fetch/objects/object-data.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import {
	compactParts,
	compactRounds,
	errorDecimals,
	formatAtLeast,
	formatNumber,
	isolatedQuantity,
	sigFigures,
	type Parts
} from '#lib/format/quantities.ts';
import { published, written, type Quantity, type Written } from '#lib/format/published.ts';
import {
	ageReading,
	COMPACT_COUNT,
	lightYearsReading,
	solarMassReading,
	type Reading
} from '#lib/format/readings.ts';
import {
	boundErrors,
	formatDeclination,
	formatRightAscension,
	withBounds
} from '#lib/format/star.ts';
import { RENDER_EPOCH } from '#lib/scene/starfield/record.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { distanceCard, distanceRows, magnitudeValue } from './place-rows';
import {
	PC_LY,
	epochLabel,
	rows,
	units,
	type StarRowEntry,
	type StarSection
} from '../star/star-rows';

/** What the panel reads of a galaxy's object entry. */
export type GalaxyEntry = Pick<GlobalObjectData, 'references' | 'facts'>;

/** The pages that hold what is inside the galaxy of the Sun. */
export const HOME_GALAXY_TILES = [
	CAT_SOLAR_SYSTEM,
	CAT_STARS,
	CAT_STAR_SYSTEMS,
	CAT_PLANETARY_SYSTEMS
];

/** A length that its paper gives in parsecs, in light years, in `unit`. */
function lightYears(unit: string): Quantity {
	const figure = (pc: number): Parts => ({ value: sigFigures(pc * PC_LY), unit });
	return {
		figure,
		reading: ({ value, lower, upper }) =>
			lower === null || upper === null
				? isolatedQuantity(figure(value))
				: withBounds(value * PC_LY, lower * PC_LY, upper * PC_LY, unit, true)
	};
}

/** Light years of `pc` at the digits that `lightYears` writes them, for the
 *  plural of the unit. A value with bounds rounds at the decimals of its
 *  smaller error. */
function shownLightYears(pc: number, lower: number | null = null, upper: number | null = null) {
	const ly = pc * PC_LY;
	const errors = lower !== null && upper !== null && boundErrors(ly, lower * PC_LY, upper * PC_LY);
	if (!errors) return Number(ly.toPrecision(3));
	const scale = 10 ** errorDecimals(Math.min(errors.upperError, errors.lowerError), true);
	return Math.round(ly * scale) / scale;
}

/** A number of objects, written out. */
function count(): Quantity {
	return {
		figure: (value) => ({ value: formatNumber(value), unit: '' }),
		reading: (value) =>
			value.lower === null || value.upper === null
				? formatNumber(value.value)
				: published('').reading(value)
	};
}

/** A number of objects too large to write out: "100B", or "100 billion" when
 *  `long`. */
function compactCount(long = false): Quantity {
	const figure = (value: number) => compactParts(value, { long });
	return { figure, reading: ({ value }) => isolatedQuantity(figure(value)) };
}

/** The value of a fact and its tooltip. */
type FactReading = (write: Written, fact: GalaxyFact) => Reading;

interface FactRow {
	name: string;
	label: () => string;
	reading: FactReading;
}

const solarMass = () => published(m.symbol_solar_mass(), true);

const plain =
	(quantity: () => Quantity): FactReading =>
	(write) => ({ value: write(quantity()) });
const age: FactReading = (write) => ageReading((unit) => write(published(unit)), { galaxy: true });
/** The plural of the unit follows the value, else the end of the range. */
const length: FactReading = (write, { value, lower, upper }) =>
	lightYearsReading(
		value === undefined ? shownLightYears((upper ?? lower)!) : shownLightYears(value, lower, upper),
		(unit) => write(lightYears(unit))
	);
const mass: FactReading = (write, fact) => solarMassReading(write(solarMass()), fact);
/** A count as `countReading` writes it. The value or the end of its range
 *  sets the threshold. The tooltip also writes the count out where the
 *  compact form drops its bounds, or rounds a count that is not an estimate. */
const manyObjects: FactReading = (write, { value, lower, upper, estimate }) => {
	if ((value ?? upper ?? lower!) < COMPACT_COUNT) return { value: write(count()) };
	const bounded = value !== undefined && lower != null && upper != null;
	const rounded = [value, lower, upper].some((n) => n != null && compactRounds(n));
	const exact = bounded || (rounded && !estimate) ? write(count()) : undefined;
	const compact = write(compactCount());
	const spelled = write(compactCount(true));
	if (spelled === compact) return { value: compact, tooltip: exact };
	return { value: compact, tooltip: exact ? `${spelled} — ${exact}` : spelled };
};
const perStar = plain(() => published(''));

/** The facts of each section, in row order. A fact that the entry lacks has no row. */
const FACT_ROWS: Record<string, FactRow[]> = {
	classification: [{ name: 'age', label: m.star_row_age, reading: age }],
	structure: [
		{ name: 'half_light_radius', label: m.galaxy_row_half_light_radius, reading: length },
		{ name: 'scale_length', label: m.galaxy_row_scale_length, reading: length },
		{
			name: 'thin_disc_scale_height',
			label: m.galaxy_row_thin_disc_scale_height,
			reading: length
		},
		{
			name: 'thick_disc_scale_height',
			label: m.galaxy_row_thick_disc_scale_height,
			reading: length
		},
		{ name: 'disc_radius', label: m.galaxy_row_disc_radius, reading: length },
		{ name: 'bar_half_length', label: m.galaxy_row_bar_half_length, reading: length }
	],
	mass: [
		{ name: 'stellar_halo_mass', label: m.galaxy_row_stellar_halo_mass, reading: mass },
		{ name: 'black_hole_mass', label: m.galaxy_row_black_hole_mass, reading: mass }
	],
	rotation: [
		{
			name: 'circular_speed',
			label: m.galaxy_row_circular_speed,
			reading: plain(() => published(units().kms))
		},
		{
			name: 'orbital_period',
			label: m.galaxy_row_orbital_period,
			reading: plain(() => published(m.symbol_megaannum()))
		}
	],
	stars: [{ name: 'star_count', label: m.group_stat_stars, reading: manyObjects }],
	population: [
		{
			name: 'supernova_rate',
			label: m.galaxy_row_supernova_rate,
			reading: plain(() => published(m.galaxy_unit_per_century()))
		},
		{ name: 'planets_per_star', label: m.galaxy_row_planets_per_star, reading: perStar },
		{
			name: 'free_floating_planets_per_star',
			label: m.galaxy_row_free_floating_planets_per_star,
			reading: perStar
		},
		{ name: 'planet_count', label: m.group_stat_planets, reading: manyObjects }
	],
	companions: [
		{ name: 'globular_clusters', label: m.galaxy_row_globular_clusters, reading: plain(count) },
		{ name: 'satellite_galaxies', label: m.galaxy_row_satellite_galaxies, reading: plain(count) }
	]
};

/** A row and the works that it cites. */
interface CitedRow {
	row: StarRowEntry;
	works: readonly ValueReference[];
}

function factRow(spec: FactRow, entry: GalaxyEntry | null): CitedRow | null {
	const fact = entry?.facts?.[spec.name];
	const write = fact && written(fact);
	if (!fact || !write) return null;
	return {
		row: {
			label: spec.label(),
			...spec.reading(write, fact),
			note: fact.estimate ? m.exoplanet_estimated() : undefined
		},
		works: fact.references
	};
}

function factRows(section: string, entry: GalaxyEntry | null): (CitedRow | null)[] {
	return FACT_ROWS[section].map((spec) => factRow(spec, entry));
}

/** A row of a value of the Redshift row, with the works of its column group.
 *  A string is a value with no tooltip. */
function groupRow(
	label: string,
	reading: Reading | string | null,
	group: GalaxyGroup,
	entry: GalaxyEntry | null
): CitedRow | null {
	if (reading === null) return null;
	const works = entry?.references?.[group] ?? [];
	const row = typeof reading === 'string' ? { label, value: reading } : { label, ...reading };
	return { row, works };
}

/** Mirrors ``ESTIMATED_SOURCES`` in ``data/extrasolar/galaxies/kinds.py``. */
const ESTIMATED_SOURCE = 'galaxy-zoo-desi';

const SEYFERT_PREFIX = 'seyfert-';

function activityName(value: string): string {
	if (value === 'liner') return m.galaxy_activity_liner();
	if (value === 'seyfert') return m.galaxy_activity_seyfert();
	if (value.startsWith(SEYFERT_PREFIX)) {
		return m.galaxy_activity_seyfert_type({ type: value.slice(SEYFERT_PREFIX.length) });
	}
	return value;
}

/** The values of `radio_class`: radio galaxies, then blazars. */
const RADIO_CLASSES: Record<string, () => string> = {
	'fr-i': m.galaxy_radio_fr_i,
	'fr-ii': m.galaxy_radio_fr_ii,
	'radio-galaxy': m.galaxy_radio_galaxy,
	'bl-lac': m.galaxy_radio_bl_lac,
	fsrq: m.galaxy_kind_fsrq,
	blazar: m.galaxy_blazar_uncertain
};

/** The row kinds of the dwarfs. The FSRQ row kind is the radio class `fsrq`. */
const DWARF_KINDS: Record<string, () => string> = {
	'ultra-faint-dwarf': m.galaxy_kind_ultra_faint_dwarf,
	'transition-dwarf': m.galaxy_kind_transition_dwarf
};

function flagRow(label: string, flag: KindFlag | null): StarRowEntry | null {
	if (!flag) return null;
	return {
		label,
		value: flag.value ? m.galaxy_value_yes() : m.galaxy_value_no(),
		note: flag.source === ESTIMATED_SOURCE ? m.exoplanet_estimated() : undefined
	};
}

/** The family letters of a revised Hubble type. Mirrors `_FAMILY_LETTERS` in
 *  `data/constants/galaxies/families.py`. */
const FAMILY_LETTERS = /^[SI](AB|A|B)/;

/** The bar of the family masks. A type that states a family gives the bar
 *  where `bar` is null, or where `bar` is an estimate and the type is
 *  published. Mirrors the bar rule in `data/extrasolar/galaxies/kinds.py`. */
function barOf(row: GalaxyRow): KindFlag | null {
	const family = FAMILY_LETTERS.exec(row.morphologicalType ?? '')?.[1];
	const { bar, morphologySource } = row;
	const typeWins =
		!bar || (bar.source === ESTIMATED_SOURCE && morphologySource !== ESTIMATED_SOURCE);
	if (!family || !typeWins) return bar;
	return { value: family !== 'A', source: morphologySource };
}

/** The kind values of the Redshift row, and the dwarf class of `kinds`, the
 *  galaxy's families from its masks. */
function kindRows(row: GalaxyRow | null, kinds: readonly string[]): (StarRowEntry | null)[] {
	const dwarf = kinds.map((kind) => DWARF_KINDS[kind]).find(Boolean);
	const activity = row?.activityClass;
	const radio = row?.radioClass;
	return [
		dwarf ? { label: m.galaxy_row_dwarf_class(), value: dwarf() } : null,
		flagRow(m.galaxy_row_bar(), row && barOf(row)),
		flagRow(m.galaxy_row_ring(), row?.ring ?? null),
		flagRow(m.galaxy_row_interacting(), row?.interacting ?? null),
		flagRow(m.galaxy_row_void(), row?.inVoid ?? null),
		activity ? { label: m.galaxy_row_activity(), value: activityName(activity) } : null,
		radio ? { label: m.galaxy_row_radio_class(), value: RADIO_CLASSES[radio]?.() ?? radio } : null
	];
}

/** Rows of the catalogue columns, whose catalogues the sources footer credits. */
function catalogueRows(entries: (StarRowEntry | null)[]): (CitedRow | null)[] {
	return entries.map((entry) => entry && { row: entry, works: [] });
}

const DIAMETER_NOTES: Record<DiameterDefinition, () => string> = {
	d25: m.galaxy_diameter_d25,
	'd25-r': m.galaxy_diameter_d25_r,
	holmberg: m.galaxy_diameter_holmberg,
	'below-holmberg': m.galaxy_diameter_below_holmberg,
	'total-ks': m.galaxy_diameter_total_ks,
	'half-light': m.galaxy_diameter_half_light
};

/** The size and orientation on the sky. */
function shapeRows(shape: GalaxyRow['shape']): (StarRowEntry | null)[] {
	if (!shape) return [];
	const angle = (label: string, value: number | null): StarRowEntry | null =>
		value === null ? null : { label, value: ltrIsolate(`${sigFigures(value)}°`) };
	const { diameter, definition, axisRatio } = shape;
	return [
		{
			label: m.galaxy_row_angular_diameter(),
			value: isolatedQuantity({
				value: sigFigures(diameter),
				unit: m.symbol_arcminute(),
				tight: true
			}),
			note: definition ? DIAMETER_NOTES[definition]() : undefined
		},
		axisRatio === null
			? null
			: { label: m.galaxy_row_axis_ratio(), value: sigFigures(axisRatio, 2) },
		angle(m.galaxy_row_inclination(), shape.inclination),
		angle(m.galaxy_row_position_angle(), shape.positionAngle)
	];
}

/** The V and W1 magnitudes, and the absolute V of a dwarf. */
function brightnessRows(galaxy: GalaxyRow | null): (StarRowEntry | null)[] {
	const { w1, v, absoluteV } = galaxy ?? { w1: null, v: null, absoluteV: null };
	return [
		v && {
			label: m.star_row_apparent_v(),
			definition: m.tooltip_apparent_magnitude(),
			value: magnitudeValue(v.mag, v.error)
		},
		w1 && {
			label: m.galaxy_row_w1(),
			value: magnitudeValue(w1.mag, w1.error),
			note: w1.partial ? m.galaxy_w1_partial() : undefined
		},
		absoluteV === null
			? null
			: {
					label: m.star_row_absolute_v(),
					definition: m.tooltip_absolute_magnitude(),
					value: magnitudeValue(absoluteV, null)
				}
	];
}

/** A mass of the Redshift row in solar masses. */
function massValue(value: BoundedValue | null): Reading | null {
	return value && solarMassReading(solarMass().reading(value), value);
}

interface CitedSection {
	key: string;
	title: string;
	rows: (CitedRow | null)[];
}

function citedSections(
	row: GalaxyRow | null,
	entry: GalaxyEntry | null,
	home: boolean,
	kinds: readonly string[] = []
): CitedSection[] {
	const type = row?.morphologicalType;
	const { ra, dec } = row ?? { ra: null, dec: null };
	const place = ra !== null && dec !== null;
	const adopted = home ? null : (row?.adopted ?? null);
	const distance = home ? row?.distance : null;
	const rate = published(m.symbol_solar_mass_per_year());
	return [
		{
			key: 'classification',
			title: m.classification(),
			rows: [
				groupRow(m.galaxy_row_morphology(), type ? ltrIsolate(type) : null, 'morphology', entry),
				...catalogueRows(kindRows(row, kinds)),
				...factRows('classification', entry)
			]
		},
		{
			key: 'distance',
			title: m.star_stat_distance(),
			rows: catalogueRows(
				distanceRows(adopted, row?.lightTravelTime ?? null, row?.redshift ?? null)
			)
		},
		{
			key: 'structure',
			title: m.tab_structure(),
			rows: [...factRows('structure', entry), ...catalogueRows(shapeRows(row?.shape ?? null))]
		},
		{
			key: 'mass',
			title: m.star_stat_mass(),
			rows: [
				groupRow(m.galaxy_row_total_mass(), massValue(row?.totalMass ?? null), 'total_mass', entry),
				groupRow(
					m.galaxy_row_stellar_mass(),
					massValue(row?.stellarMass ?? null),
					'stellar_mass',
					entry
				),
				...factRows('mass', entry)
			]
		},
		{ key: 'rotation', title: m.rotation(), rows: factRows('rotation', entry) },
		{
			key: 'population',
			title: m.galaxy_section_population(),
			rows: [
				...factRows('stars', entry),
				groupRow(
					m.galaxy_row_star_formation_rate(),
					row?.starFormationRate ? rate.reading(row.starFormationRate) : null,
					'star_formation_rate',
					entry
				),
				...factRows('population', entry)
			]
		},
		{
			key: 'brightness',
			title: m.star_section_brightness(),
			rows: catalogueRows(brightnessRows(row))
		},
		{
			key: 'companions',
			title: m.galaxy_section_companions(),
			rows: factRows('companions', entry)
		},
		{
			key: 'position',
			title: m.star_section_position(),
			rows: [
				groupRow(
					m.star_row_ra(),
					place ? formatRightAscension(ra!, dec!, null) : null,
					'position',
					entry
				),
				groupRow(m.star_row_dec(), place ? formatDeclination(dec!, null) : null, 'position', entry),
				place
					? { row: { label: m.orbit_epoch(), value: epochLabel(RENDER_EPOCH) }, works: [] }
					: null,
				groupRow(
					m.galaxy_row_centre_distance(),
					distance
						? lightYearsReading(
								shownLightYears(distance.value, distance.lower, distance.upper),
								(unit) => lightYears(unit).reading(distance)
							)
						: null,
					'distance',
					entry
				)
			]
		}
	];
}

function present(entries: (CitedRow | null)[]): CitedRow[] {
	return entries.filter((entry): entry is CitedRow => entry !== null);
}

/** What the catalogue holds, which is not what the galaxy holds. */
function catalogueSection(counts: CatalogueCounts): StarSection {
	const row = (label: string, value: number | null): StarRowEntry | null =>
		value === null ? null : { label, value: formatNumber(value) };
	return {
		key: 'catalogue',
		title: m.galaxy_section_catalogue(),
		rows: rows([
			row(m.group_stat_stars(), counts.stars),
			row(m.about_data_kind_star_systems(), counts.starSystems),
			row(m.group_stat_planets(), counts.planets)
		])
	};
}

/** What the panel knows of the galaxy beyond its rows. */
export interface GalaxyPlace {
	/** It holds the Sun: its distance is the Sun's to its centre. */
	home?: boolean;
	/** What the catalogue holds of the galaxy; null for a galaxy whose objects
	 *  the catalogue does not hold. */
	counts?: CatalogueCounts | null;
	/** Wikidata's "part of": the groups of the galaxy, which say what it is. */
	partOf?: readonly EntityRef[];
	/** The galaxy's families from its masks, the row kinds included. */
	kinds?: readonly string[];
}

/** The sections of a galaxy's panel, in order; an empty one is left out. */
export function galaxySections(
	row: GalaxyRow | null,
	entry: GalaxyEntry | null,
	{ home = false, counts = null, partOf = [], kinds = [] }: GalaxyPlace = {}
): StarSection[] {
	const sections: StarSection[] = citedSections(row, entry, home, kinds).map(
		({ key, title, rows }) => ({
			key,
			title,
			rows: present(rows).map((cited) => cited.row)
		})
	);
	if (partOf.length > 0) {
		const groups = { label: m.property_name_part_of(), value: '', entities: [...partOf] };
		sections.find((section) => section.key === 'classification')?.rows.push(groups);
	}
	if (counts) sections.push(catalogueSection(counts));
	return sections.filter((section) => section.rows.length > 0);
}

/** The works that the panel cites, each once, in panel order. */
export function galaxyWorks(
	row: GalaxyRow | null,
	entry: GalaxyEntry | null,
	home = false
): ValueReference[] {
	const works = citedSections(row, entry, home).flatMap(({ rows }) =>
		present(rows).flatMap((cited) => cited.works)
	);
	return [...new Map(works.map((work) => [work.url, work])).values()];
}

/** The width of the disc: twice its radius, a limit when the radius is one. */
function discDiameter({ value, lower, upper }: GalaxyFact): Reading | null {
	const radius = value ?? (upper === undefined ? lower : undefined);
	if (radius === undefined) return null;
	return lightYearsReading(shownLightYears(2 * radius), (unit) => {
		const figure = isolatedQuantity(lightYears(unit).figure(2 * radius));
		return value === undefined ? formatAtLeast(figure) : figure;
	});
}

const MAX_CARDS = 3;

/** The cards, one row, the first three of: how far, how many stars, how
 *  wide, its type. */
export function galaxyStats(
	row: GalaxyRow | null,
	entry: GalaxyEntry | null,
	home = false
): Stat[][] {
	const stars = entry?.facts?.star_count;
	const writeStars = stars && written(stars);
	const radius = entry?.facts?.disc_radius;
	const diameter = radius && discDiameter(radius);
	const type = row?.morphologicalType;
	const cards: (Stat | null)[] = [
		distanceCard(home ? null : (row?.adopted ?? null)),
		stars && writeStars
			? {
					label: m.group_stat_stars(),
					...manyObjects(writeStars, stars),
					note: stars.estimate ? m.exoplanet_estimated() : undefined
				}
			: null,
		diameter ? { label: m.diameter(), ...diameter } : null,
		type ? { label: m.galaxy_stat_type(), value: ltrIsolate(type) } : null
	];
	const shown = cards.filter((card): card is Stat => card !== null).slice(0, MAX_CARDS);
	return shown.length ? [shown] : [];
}
