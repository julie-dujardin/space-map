/**
 * The plots of telescope sizes by the year of first light: the mirrors or the
 * dishes around one telescope, or both on a type page.
 */

import {
	isDish,
	type ObservatoryIndex,
	type ObservatoryPlace
} from '#lib/fetch/nomenclature/observatories.ts';
import type { TelescopeKind } from '#lib/fetch/nomenclature/details.ts';
import { parseIsoDate, yearLabel } from '#lib/format/date.ts';
import { formatQuantity } from '#lib/format/quantities.ts';
import * as m from '#lib/paraglide/messages.js';
import { PLOT_COLOURS, type PlotPoints, type ScatterConfig } from './kind-plot.ts';

export type Collector = 'mirror' | 'dish';

const MIRROR_KINDS = new Set<TelescopeKind | undefined>(['optical', 'solar', 'gamma-ray']);

/** What gathers the light of a telescope. Null for a detector without either. */
export function collectorOf(place: Pick<ObservatoryPlace, 'kind' | 'light'>): Collector | null {
	if (isDish(place)) return 'dish';
	return MIRROR_KINDS.has(place.kind) ? 'mirror' : null;
}

/** The plots start here: of the telescopes before it, the list has too few to
 *  tell which was the largest. */
const FIRST_YEAR = 1945;

/** First light in years, with the part of the year where the date has one. */
function firstLight(place: ObservatoryPlace): number | null {
	const parsed = place.first_light ? parseIsoDate(place.first_light) : null;
	if (!parsed) return null;
	const { date, month } = parsed;
	return date.getUTCFullYear() + (month > 0 ? date.getUTCMonth() / 12 : 0);
}

interface Sample {
	id: string;
	name: string;
	x: number;
	y: number;
}

/** The telescopes of one collector with both a size and a first light, by date.
 *  Gamma-ray mirrors only focus flashes: their sizes compare to no other. */
function samples(index: ObservatoryIndex, collector: Collector): Sample[] {
	return Object.entries(index.places)
		.flatMap(([id, place]) => {
			if (place.kind === 'gamma-ray' || collectorOf(place) !== collector) return [];
			const x = firstLight(place);
			if (x === null || x < FIRST_YEAR || !place.aperture_m) return [];
			return [{ id, name: place.name, x, y: place.aperture_m }];
		})
		.sort((a, b) => a.x - b.x);
}

/** Each telescope larger than all before it. */
function records(all: Sample[]): Sample[] {
	let largest = 0;
	return all.filter((s) => {
		if (s.y <= largest) return false;
		largest = s.y;
		return true;
	});
}

function points(groups: { samples: Sample[]; colour: string }[], named: Sample[], own?: string) {
	const all = groups.flatMap((g) => g.samples);
	return {
		// Lit points are drawn larger: there are few.
		family: true,
		points: groups.flatMap((g) =>
			g.samples.map((s) => ({ ...s, colour: g.colour, ring: false, top: true }))
		),
		named: named.map((s) => ({ ...s, labelled: true, own: s.id === own })),
		xs: all.map((s) => s.x),
		ys: all.map((s) => s.y),
		lit: all.length,
		background: 0,
		estimated: 0
	} satisfies PlotPoints;
}

function config(yLabel: () => string, yTip: () => string): ScatterConfig {
	return {
		x: {
			scale: 'linear',
			label: m.telescope_first_light,
			tip: m.telescope_first_light,
			format: (v) => yearLabel(Math.floor(v)),
			tick: yearLabel
		},
		y: {
			scale: 'log',
			label: yLabel,
			tip: yTip,
			format: (value) => formatQuantity({ value, unit: 'metre' })
		},
		named: { r: 2.5, dropCrowded: true }
	};
}

export interface TelescopePlot {
	config: ScatterConfig;
	data: PlotPoints;
	/** The largest telescope of each time. */
	steps?: { x: number; y: number }[];
}

/** The telescopes of the same collector around `id`, or null where its size or
 *  first light is unknown. */
export function telescopePlot(index: ObservatoryIndex, id: string): TelescopePlot | null {
	const place = index.places[id];
	const collector = place && collectorOf(place);
	if (!collector) return null;
	const all = samples(index, collector);
	const own = all.find((s) => s.id === id);
	if (!own) return null;
	const steps = records(all);
	return {
		config:
			collector === 'mirror'
				? config(m.telescope_plot_axis_mirror, m.telescope_mirror)
				: config(m.telescope_plot_axis_dish, m.telescope_dish),
		// The own name first: labels are placed in this order.
		data: points(
			[{ samples: all, colour: PLOT_COLOURS.other }],
			[own, ...steps.filter((s) => s !== own)],
			id
		),
		steps
	};
}

export const COLLECTOR_COLOURS: Record<Collector, string> = {
	mirror: PLOT_COLOURS.lit,
	dish: PLOT_COLOURS.minimum
};

/** Every telescope with a size and a first light, mirrors and dishes apart. */
export function allTelescopesPlot(index: ObservatoryIndex): TelescopePlot {
	const mirrors = samples(index, 'mirror');
	const dishes = samples(index, 'dish');
	return {
		config: config(m.telescope_plot_axis_size, m.telescope_aperture),
		data: points(
			[
				{ samples: mirrors, colour: COLLECTOR_COLOURS.mirror },
				{ samples: dishes, colour: COLLECTOR_COLOURS.dish }
			],
			[...records(mirrors), ...records(dishes)]
		)
	};
}
