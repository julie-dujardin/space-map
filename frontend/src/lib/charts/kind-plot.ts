/**
 * The scatter plots of the kind pages, by the keys of a bundle's
 * `scatter_plots` (docs/export-format/groups.md, "Kind scatter plots").
 *
 * A root page (Stars, Planets, Galaxies) draws the background of a plot
 * file. A family page draws the background in grey and lights its own
 * members, from the background and from the file's `extra` rows.
 */

import type { KindPlotBlock, KindPlotFile } from '#lib/fetch/groups/kind-plot.ts';
import { STAR_FAMILY_SLUG_PREFIX } from '#lib/fetch/groups/registry.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { familyLabel } from '#lib/format/group.ts';
import { SUN_WORDS } from '#lib/format/light.ts';
import {
	formatMultiple,
	formatNumber,
	formatUnit,
	joinParts,
	scientificNotation,
	sigFigures,
	superscript,
	ucfirst
} from '#lib/format/quantities.ts';
import { formatTemperature } from '#lib/format/temperature.ts';
import * as m from '#lib/paraglide/messages.js';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';
import { formatPeriod } from '#lib/format/duration.ts';
import { galaxyColours } from '#lib/scene/starfield/galaxy-light.ts';

/** A point of the page, an other point, and a minimum value. Validated as a
 *  set against the light and the dark surface; a minimum is also a ring. */
export const PLOT_COLOURS = { lit: '#4f8fd0', other: '#8a8a8a', minimum: '#c47a2c' } as const;

const STAGE_COLOURS: Record<string, string> = {
	'main-sequence': '#3b7be0',
	subgiant: '#1f9e8f',
	giant: '#c7900f',
	supergiant: '#d2452a',
	'white-dwarf': '#a8388f'
};

const SUN_ID = 'naif-10';
// How a value is known, in a flag column.
const MINIMUM = 1;
const ESTIMATED = 2;
// The colour–magnitude plot has no K-correction: past this redshift the
// survey's g − r is that of a bluer band of the galaxy's own light.
const GALAXY_MAX_Z = 0.1;
// Manchester et al. 2005 (ATNF catalogue), eqs. 2 and 3: the characteristic
// age P / 2Ṗ and the surface dipole field 3.2 × 10¹⁹ (P Ṗ)^½ G.
const FIELD_PER_ROOT_P_PDOT = 3.2e19;
const SECONDS_PER_YEAR = 365.25 * 86400;
// Chen & Ruderman 1993, eqs. 6 and 9: the death lines a log B − b log P = c,
// with B in G and P in s, as [a, b, c]. They bound the paper's death valley.
// The paper does not give its field constant. The conversion to Ṗ with
// FIELD_PER_ROOT_P_PDOT is ours.
const DEATH_LINES: [number, number, number][] = [
	[4, 7.5, 49.3],
	[7, 13, 78]
];

/** How a set of lines is drawn: its SVG dash pattern, stroke width and line cap. */
export const LINE_STYLES = {
	solid: { dash: undefined, width: 0.8, cap: 'butt' },
	dashed: { dash: '3 2', width: 0.8, cap: 'butt' },
	// Round caps turn the zero-length dashes into dots.
	dotted: { dash: '0 2.5', width: 1.4, cap: 'round' }
} as const;

export interface PlotAxis {
	column: string;
	scale: 'linear' | 'log';
	/** The axis title, with its unit. */
	label: () => string;
	/** The tooltip's name of the value, without its unit. */
	tip: () => string;
	/** The tooltip's value with its unit; three significant figures by default,
	 *  for a value with no unit. */
	format?: (v: number) => string;
	/** A column of how the value is known: a minimum draws a ring, an
	 *  estimate is left out and counted. */
	flag?: string;
	/** The tooltip's name of a minimum value. */
	minimumTip?: () => string;
	/** A fixed domain, low to high. The plot leaves out a value outside it. */
	domain?: [number, number];
	ticks?: number[];
	/** The text of a tick; a plain number or a power of ten by default. */
	tick?: (v: number) => string;
	/** High values at the left, or at the bottom. */
	reversed?: boolean;
}

/** Lines of one kind: a field or an age, each line at one value, or the
 *  bounds of a region. */
export interface LineSet {
	legend: () => string;
	style: keyof typeof LINE_STYLES;
	/** The end of each line its label sits at: the left or the right one. */
	labelAt: 'start' | 'end';
	/** An empty label draws the line alone. */
	lines: { label: string; y: (x: number) => number }[];
	/** The work the lines come from, for the sources footer. */
	source?: { label: () => string; url: string; note: () => string };
}

/** What the drawing of a plot needs of its config. */
export interface ScatterConfig {
	x: Omit<PlotAxis, 'column'>;
	y: Omit<PlotAxis, 'column'>;
	/** Height over width. Without it the chart has a fixed height. */
	aspect?: number;
	/** Small dots, for a dense sample. */
	fine?: boolean;
	/** The colour of the plot area at each y value. It fades toward the high
	 *  x values, the faint end of a magnitude axis. */
	tint?: (y: number) => string;
	/** The radius of the dots of named points, and whether a name with no free
	 *  spot is left out. */
	named?: { r: number; dropCrowded?: boolean };
}

export interface KindPlotConfig extends ScatterConfig {
	file: string;
	title: () => string;
	/** What the plot shows, in a line under its title. */
	about: () => string;
	x: PlotAxis;
	y: PlotAxis;
	/** The root page colours its points by the class in this column. */
	classes?: { column: string; names: string; colours: Record<string, string> };
	/** Points to name: the star plot's `named` rows, the planet plot's Solar
	 *  System rows, or the galaxy plot's `landmarks`. `r` is the radius of
	 *  their dots; `legend` names them in the legend. */
	named?: {
		from: 'named' | 'solar' | 'landmarks';
		labelled: (id: string) => boolean;
		r: number;
		legend?: () => string;
	};
	/** The legend of a root page's points, beside its minimum values. */
	pointLabel?: () => string;
	/** The legend of a ring. */
	ringLabel?: () => string;
	/** Rows the plot leaves out of every page. */
	keep?: (block: KindPlotBlock, i: number) => boolean;
	/** What the grey points are, for a sampled file. */
	sample?: (count: number) => string;
	lines?: () => LineSet[];
}

function times(ratio: number): string {
	return m.earth_times({ value: ltrIsolate(sigFigures(ratio)), spelled: 'no' });
}

function sunTimes(ratio: number): string {
	return formatMultiple(ratio, { words: SUN_WORDS });
}

function spinPeriod(seconds: number): string {
	return formatPeriod(seconds / SECONDS_PER_DAY);
}

/** The colour that the 3D map gives a galaxy of this g − r. */
function galaxyTint(gr: number): string {
	const [r, g, b] = galaxyColours(Float32Array.of(gr), new Uint8Array(3));
	return `rgb(${r} ${g} ${b})`;
}

function powerLabel(v: number): string {
	return `10${superscript(Math.round(Math.log10(v)))}`;
}

const PLANET_MASS: PlotAxis = {
	column: 'mass',
	scale: 'log',
	flag: 'mass_flag',
	minimumTip: m.planet_plot_legend_minimum,
	label: m.planet_plot_axis_mass,
	tip: m.exoplanet_mass,
	format: times
};

/** An orbital period in days, in the column `column`. */
function orbitalPeriod(column: string): PlotAxis {
	return {
		column,
		scale: 'log',
		label: m.kind_plot_axis_orbital_period,
		tip: m.orbital_period,
		format: (days) => formatPeriod(days)
	};
}

const SPIN_PERIOD: PlotAxis = {
	column: 'spin_period',
	scale: 'log',
	label: m.kind_plot_axis_spin_period,
	tip: m.kind_plot_tip_spin_period,
	format: spinPeriod
};

const BLACK_HOLE_MASS: PlotAxis = {
	column: 'mass',
	scale: 'log',
	label: m.kind_plot_axis_black_hole_mass,
	tip: m.kind_plot_tip_black_hole_mass,
	format: sunTimes
};

export const KIND_PLOTS: Record<string, KindPlotConfig> = {
	'star-hr': {
		file: '__star_plot__.json.gz',
		title: m.star_plot_title,
		about: m.kind_plot_about_star_hr,
		x: {
			column: 'bp_rp',
			scale: 'linear',
			label: m.star_plot_axis_colour,
			tip: m.kind_plot_tip_bp_rp,
			domain: [-0.8, 6],
			ticks: [0, 2, 4, 6]
		},
		// Bright stars at the top, by the diagram's convention.
		y: {
			column: 'abs_g',
			scale: 'linear',
			label: m.star_plot_axis_magnitude,
			tip: m.kind_plot_tip_abs_g,
			domain: [-7, 17],
			ticks: [-5, 0, 5, 10, 15],
			reversed: true
		},
		aspect: 8 / 7,
		fine: true,
		classes: { column: 'stage', names: 'stages', colours: STAGE_COLOURS },
		named: { from: 'named', labelled: (id) => id === SUN_ID, r: 3 },
		sample: (count) => m.star_plot_sample({ count: formatNumber(count) })
	},
	'planet-mass-radius': {
		file: '__planet_plot__.json.gz',
		title: m.planet_plot_mass_radius_title,
		about: m.kind_plot_about_planet_mass_radius,
		x: PLANET_MASS,
		y: {
			column: 'radius',
			scale: 'log',
			flag: 'radius_flag',
			label: m.planet_plot_axis_radius,
			tip: () => ucfirst(m.property_name_radius()),
			format: times
		},
		named: { from: 'solar', labelled: () => true, r: 3.5, legend: m.tab_solar_system },
		pointLabel: m.planet_plot_legend_measured,
		ringLabel: m.planet_plot_legend_minimum
	},
	'planet-mass-axis': {
		file: '__planet_plot__.json.gz',
		title: m.planet_plot_mass_distance_title,
		about: m.kind_plot_about_planet_mass_axis,
		x: {
			column: 'semi_major_axis',
			scale: 'log',
			flag: 'semi_major_axis_flag',
			label: m.scatter_axis_a,
			tip: m.semi_major_axis,
			format: (v) => joinParts({ value: sigFigures(v), unit: formatUnit('astronomical_unit') })
		},
		y: PLANET_MASS,
		named: { from: 'solar', labelled: () => true, r: 3.5, legend: m.tab_solar_system },
		pointLabel: m.planet_plot_legend_measured,
		ringLabel: m.planet_plot_legend_minimum
	},
	'pulsar-p-pdot': {
		file: '__pulsar_plot__.json.gz',
		title: m.kind_plot_p_pdot_title,
		about: m.kind_plot_about_pulsar_p_pdot,
		x: { ...SPIN_PERIOD, column: 'period' },
		y: {
			column: 'period_derivative',
			scale: 'log',
			label: m.kind_plot_axis_period_derivative,
			tip: m.pulsar_row_period_derivative
		},
		lines: () => [
			{
				legend: m.kind_plot_legend_field,
				style: 'solid',
				labelAt: 'start',
				lines: [1e8, 1e10, 1e12, 1e14].map((b) => ({
					label: m.kind_plot_line_field({ value: powerLabel(b) }),
					y: (p) => (b / FIELD_PER_ROOT_P_PDOT) ** 2 / p
				}))
			},
			{
				legend: m.kind_plot_legend_age,
				style: 'dashed',
				labelAt: 'end',
				lines: [1e3, 1e5, 1e7, 1e9].map((age) => ({
					label: m.kind_plot_line_age({ value: powerLabel(age) }),
					y: (p) => p / (2 * age * SECONDS_PER_YEAR)
				}))
			},
			{
				legend: m.kind_plot_legend_death_valley,
				style: 'dotted',
				labelAt: 'end',
				lines: DEATH_LINES.map(([a, b, c]) => ({
					label: '',
					y: (p) => (10 ** ((2 * c) / a) * p ** ((2 * b) / a - 1)) / FIELD_PER_ROOT_P_PDOT ** 2
				})),
				source: {
					label: m.source_chen_ruderman_1993_name,
					url: 'https://doi.org/10.1086/172129',
					note: m.kind_plot_death_lines_note
				}
			}
		]
	},
	'pulsar-companion': {
		file: '__pulsar_plot__.json.gz',
		title: m.kind_plot_companion_title,
		about: m.kind_plot_about_pulsar_companion,
		x: orbitalPeriod('binary_period'),
		y: {
			column: 'companion_mass',
			scale: 'log',
			flag: 'companion_mass_flag',
			minimumTip: m.planet_plot_legend_minimum,
			label: m.kind_plot_axis_companion_mass,
			tip: m.pulsar_row_companion_mass,
			format: sunTimes
		},
		ringLabel: m.planet_plot_legend_minimum
	},
	'white-dwarf-teff-mass': {
		file: '__white_dwarf_plot__.json.gz',
		title: m.kind_plot_white_dwarf_title,
		about: m.kind_plot_about_white_dwarf_teff_mass,
		x: {
			column: 'teff',
			scale: 'log',
			label: m.kind_plot_axis_teff,
			tip: m.kind_plot_tip_teff,
			// In kelvin, as its axis.
			format: (k) => ltrIsolate(formatTemperature({ value: k, unit: 'kelvin' }, 'kelvin'))
		},
		y: {
			column: 'mass',
			scale: 'linear',
			label: m.kind_plot_axis_mass,
			tip: m.star_stat_mass,
			format: sunTimes
		},
		fine: true,
		sample: (count) => m.kind_plot_sample_white_dwarfs({ count: formatNumber(count) })
	},
	'x-ray-binary-corbet': {
		file: '__x_ray_binary_plot__.json.gz',
		title: m.kind_plot_corbet_title,
		about: m.kind_plot_about_x_ray_binary_corbet,
		x: orbitalPeriod('orbital_period'),
		y: SPIN_PERIOD
	},
	'x-ray-binary-donor': {
		file: '__x_ray_binary_plot__.json.gz',
		title: m.kind_plot_donor_title,
		about: m.kind_plot_about_x_ray_binary_donor,
		x: orbitalPeriod('orbital_period'),
		y: {
			column: 'donor_mass',
			scale: 'log',
			label: m.kind_plot_axis_donor_mass,
			tip: m.kind_plot_tip_donor_mass,
			format: sunTimes
		}
	},
	'black-hole-host-mass': {
		file: '__black_hole_plot__.json.gz',
		title: m.kind_plot_host_mass_title,
		about: m.kind_plot_about_black_hole_host_mass,
		x: {
			column: 'host_stellar_mass',
			scale: 'log',
			label: m.kind_plot_axis_host_mass,
			tip: m.kind_plot_tip_host_mass,
			format: sunTimes
		},
		y: BLACK_HOLE_MASS
	},
	'black-hole-host-ks': {
		file: '__black_hole_plot__.json.gz',
		title: m.kind_plot_host_ks_title,
		about: m.kind_plot_about_black_hole_host_ks,
		x: {
			column: 'host_abs_ks',
			scale: 'linear',
			label: m.kind_plot_axis_host_ks,
			tip: m.kind_plot_tip_host_ks,
			reversed: true
		},
		y: BLACK_HOLE_MASS
	},
	'galaxy-colour-magnitude': {
		file: '__galaxy_plot__.json.gz',
		title: m.kind_plot_colour_magnitude_title,
		about: m.kind_plot_about_galaxy_colour_magnitude,
		// Bright galaxies at the right, by the diagram's convention.
		x: {
			column: 'abs_r',
			scale: 'linear',
			label: m.kind_plot_axis_abs_r,
			tip: m.kind_plot_tip_abs_r,
			reversed: true
		},
		// Some survey colours are wrong (g − r of 2 to 5 for a dwarf galaxy);
		// about 1 point in 400 falls outside.
		y: {
			column: 'g_r',
			scale: 'linear',
			label: m.kind_plot_axis_g_r,
			tip: m.kind_plot_tip_g_r,
			domain: [-0.6, 1.8],
			ticks: [-0.5, 0, 0.5, 1, 1.5]
		},
		named: {
			from: 'landmarks',
			labelled: () => true,
			r: 3.5,
			legend: m.kind_plot_legend_local_group
		},
		tint: galaxyTint,
		// A galaxy with no redshift has a distance of its own, so it is near.
		keep: (block, i) => {
			const z = (block.z as (number | null)[] | undefined)?.[i];
			return z == null || z < GALAXY_MAX_Z;
		},
		sample: (count) => m.kind_plot_sample_galaxies({ count: formatNumber(count) })
	},
	'nebula-sigma-d': {
		file: '__nebula_plot__.json.gz',
		title: m.kind_plot_sigma_d_title,
		about: m.kind_plot_about_nebula_sigma_d,
		x: {
			column: 'diameter',
			scale: 'log',
			label: m.kind_plot_axis_diameter,
			tip: m.kind_plot_tip_diameter,
			format: (pc) => joinParts({ value: sigFigures(pc), unit: m.symbol_parsec() })
		},
		y: {
			column: 'surface_brightness',
			scale: 'log',
			label: m.kind_plot_axis_surface_brightness,
			tip: m.kind_plot_tip_surface_brightness,
			format: (v) =>
				ltrIsolate(
					joinParts({ value: scientificNotation(v, 3), unit: m.symbol_radio_surface_brightness() })
				)
		}
	},
	'system-e-period': {
		file: '__system_plot__.json.gz',
		title: m.kind_plot_system_title,
		about: m.kind_plot_about_system_e_period,
		x: orbitalPeriod('period'),
		y: {
			column: 'eccentricity',
			scale: 'linear',
			label: m.scatter_axis_e,
			tip: m.eccentricity,
			domain: [0, 1],
			ticks: [0, 0.2, 0.4, 0.6, 0.8, 1]
		},
		sample: (count) => m.kind_plot_sample_orbits({ count: formatNumber(count) })
	}
};

/** A point in data units, in the colour it is drawn. */
export interface PlotPoint {
	x: number;
	y: number;
	/** The object id; null in a file without ids. */
	id: string | null;
	name: string | null;
	colour: string;
	/** A minimum value: a ring. */
	ring: boolean;
	/** Drawn over the other points: the page's own, or a root page's classified ones. */
	top: boolean;
}

export interface NamedPoint {
	id: string;
	x: number;
	y: number;
	name: string;
	labelled: boolean;
	/** The object of the page: a larger dot and a bold name. */
	own?: boolean;
}

export interface PlotPoints {
	/** A family page: the points it lights are its own. */
	family: boolean;
	/** In drawing order: the other points first. */
	points: PlotPoint[];
	named: NamedPoint[];
	/** The values of every point the plot can draw, on any page: the axes
	 *  span them, so every page of a plot has the same frame. */
	xs: number[];
	ys: number[];
	/** The points the page lights. */
	lit: number;
	/** The background rows with both values: the sample a caption counts. */
	background: number;
	/** Points with both values where one is an estimate: of the page's own
	 *  on a family page. */
	estimated: number;
}

function column(block: KindPlotBlock, name: string): (number | null)[] | undefined {
	return block[name] as (number | null)[] | undefined;
}

/** `x-<id>` for an extrasolar ID; the planet plot has the object id itself. */
function objectId(id: number | string | undefined): string | null {
	if (id === undefined) return null;
	return typeof id === 'number' ? `x-${id}` : id;
}

/**
 * The points of plot `config` on page `page` (null for a root page, which
 * draws the background alone). `names` are localized names by object id: of
 * the page's listed objects and of the landmarks. A named star shows only
 * when listed there.
 */
export function plotPoints(
	file: KindPlotFile,
	config: KindPlotConfig,
	page: string | null,
	names: Record<string, string>
): PlotPoints {
	const out: PlotPoints = {
		family: page !== null,
		points: [],
		named: [],
		xs: [],
		ys: [],
		lit: 0,
		background: 0,
		estimated: 0
	};
	const top: PlotPoint[] = [];
	const sets = file.family_sets ?? [];
	const litSets = sets.map(
		(set) => page !== null && (set.published.includes(page) || set.estimated.includes(page))
	);
	const solar = config.named?.from === 'solar' ? (file.solar?.length ?? 0) : 0;
	const classes = page === null && config.classes ? config.classes : null;
	const classNames = classes ? ((file[classes.names] as string[] | undefined) ?? []) : [];

	const valid = (v: number | null | undefined, axis: PlotAxis): v is number =>
		v != null && Number.isFinite(v) && (axis.scale === 'linear' || v > 0);
	const inDomain = (v: number, axis: PlotAxis): boolean =>
		!axis.domain || (v >= axis.domain[0] && v <= axis.domain[1]);

	for (const block of [file, file.extra]) {
		if (!block) continue;
		const background = block === file;
		const xs = column(block, config.x.column) ?? [];
		const ys = column(block, config.y.column) ?? [];
		const xFlags = config.x.flag ? column(block, config.x.flag) : undefined;
		const yFlags = config.y.flag ? column(block, config.y.flag) : undefined;
		const stage = classes ? column(block, classes.column) : undefined;
		for (let i = 0; i < xs.length; i++) {
			const x = xs[i];
			const y = ys[i];
			if (!valid(x, config.x) || !valid(y, config.y)) continue;
			if (config.keep && !config.keep(block, i)) continue;
			if (background) out.background++;
			if (!inDomain(x, config.x) || !inDomain(y, config.y)) continue;
			const set = block.family_set?.[i];
			const lit = set != null && litSets[set];
			const flags = [xFlags?.[i], yFlags?.[i]];
			if (flags.includes(ESTIMATED)) {
				if (page === null ? background : lit) out.estimated++;
				continue;
			}
			out.xs.push(x);
			out.ys.push(y);
			const id = objectId(block.id?.[i]);
			if (background && i < solar && file.solar) {
				const solarId = file.solar[i];
				out.named.push({
					id: solarId,
					x,
					y,
					name: names[solarId] ?? block.name?.[i] ?? solarId,
					labelled: config.named!.labelled(solarId)
				});
				if (lit) out.lit++;
				continue;
			}
			if (!background && !lit) continue;
			const ring = flags.includes(MINIMUM);
			const point = { x, y, id, name: block.name?.[i] ?? null, ring };
			if (classes) {
				const s = stage?.[i];
				const colour = s == null ? undefined : classes.colours[classNames[s]];
				(colour ? top : out.points).push({
					...point,
					colour: colour ?? PLOT_COLOURS.other,
					top: !!colour
				});
			} else if (page === null || lit) {
				// On a tinted plot a coloured point reads as the colour of the galaxy.
				const plain = page === null && config.tint;
				top.push({
					...point,
					colour: ring ? PLOT_COLOURS.minimum : plain ? PLOT_COLOURS.other : PLOT_COLOURS.lit,
					top: true
				});
			} else {
				out.points.push({ ...point, colour: PLOT_COLOURS.other, top: false });
			}
			if (lit) out.lit++;
		}
	}
	// Rings over dots: a ring is thin and a dot would hide it.
	for (const layer of [out.points, top]) layer.sort((a, b) => Number(a.ring) - Number(b.ring));
	out.points.push(...top);

	if (config.named?.from === 'landmarks' && file.landmarks) {
		const block = file.landmarks;
		const xs = column(block, config.x.column) ?? [];
		const ys = column(block, config.y.column) ?? [];
		for (let i = 0; i < xs.length; i++) {
			const [x, y, id] = [xs[i], ys[i], objectId(block.id?.[i])];
			if (!valid(x, config.x) || !valid(y, config.y) || id === null) continue;
			if (!inDomain(x, config.x) || !inDomain(y, config.y)) continue;
			out.xs.push(x);
			out.ys.push(y);
			const name = names[id] ?? block.name?.[i] ?? id;
			out.named.push({ id, x, y, name, labelled: config.named.labelled(id) });
		}
	}
	if (config.named?.from === 'named') {
		for (const star of file.named ?? []) {
			const name = names[star.id];
			if (name === undefined) continue;
			const x = star[config.x.column as 'bp_rp' | 'abs_g'];
			const y = star[config.y.column as 'bp_rp' | 'abs_g'];
			out.named.push({ id: star.id, x, y, name, labelled: config.named.labelled(star.id) });
		}
	}
	return out;
}

/** The legend of a root page that colours its points by class: the classes,
 *  then the points with none. */
export function classLegend(
	file: KindPlotFile,
	config: KindPlotConfig
): { colour: string; label: string }[] {
	if (!config.classes) return [];
	const { colours, names } = config.classes;
	return [
		...((file[names] as string[] | undefined) ?? []).toReversed().map((stage) => ({
			colour: colours[stage] ?? PLOT_COLOURS.other,
			label: familyLabel(`${STAR_FAMILY_SLUG_PREFIX}${stage}`)
		})),
		{ colour: PLOT_COLOURS.other, label: m.star_plot_legend_unclassified() }
	];
}

/** A tooltip value: three significant figures, or on a log axis a power of
 *  ten far from 1. The tooltip takes the page's direction, so the figure is
 *  isolated: "1.2×10⁻¹⁵" would read backwards in RTL. */
export function formatPlotValue(axis: ScatterConfig['x'], v: number): string {
	if (axis.format) return axis.format(v);
	const a = Math.abs(v);
	const far = axis.scale === 'log' && a !== 0 && (a < 0.01 || a >= 1e5);
	return ltrIsolate(far ? scientificNotation(v, 3) : sigFigures(v));
}

/** The tooltip rows of a point: the name of each value and the value. */
export function tooltipRows(config: ScatterConfig, p: { x: number; y: number; ring?: boolean }) {
	return ([config.x, config.y] as const).map((axis, i): [string, string] => [
		(p.ring && axis.minimumTip?.()) || axis.tip(),
		formatPlotValue(axis, i === 0 ? p.x : p.y)
	]);
}

/**
 * The part of the segment a–b inside the box [0, w] × [0, h], or null when
 * none is (Liang–Barsky).
 */
export function clipSegment(
	a: [number, number],
	b: [number, number],
	w: number,
	h: number
): [[number, number], [number, number]] | null {
	const dx = b[0] - a[0];
	const dy = b[1] - a[1];
	let t0 = 0;
	let t1 = 1;
	const edges: [number, number][] = [
		[-dx, a[0]],
		[dx, w - a[0]],
		[-dy, a[1]],
		[dy, h - a[1]]
	];
	for (const [p, q] of edges) {
		if (p === 0) {
			if (q < 0) return null;
			continue;
		}
		const t = q / p;
		if (p < 0) t0 = Math.max(t0, t);
		else t1 = Math.min(t1, t);
		if (t0 > t1) return null;
	}
	return [
		[a[0] + t0 * dx, a[1] + t0 * dy],
		[a[0] + t1 * dx, a[1] + t1 * dy]
	];
}
