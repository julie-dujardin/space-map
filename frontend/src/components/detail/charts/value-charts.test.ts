/**
 * The value charts of a kind page label their axis at round edges and name
 * their bars in words.
 */

import { describe, expect, it } from 'vitest';
import type { BinnedChart, CountedChart } from '#lib/fetch/groups/details.ts';
import { binText, chartHint, chartLabel, chartTitle, edgeText, edgeTicks } from './value-charts';

function binned(scale: 'log' | 'linear', edges: number[], unit = 'solar_mass'): BinnedChart {
	return {
		key: 'black_hole_mass',
		unit: unit as BinnedChart['unit'],
		scale,
		edges,
		counts: edges.slice(1).map(() => 1)
	};
}

/** Four bins a decade from `first` for `n` bins, as the export rounds them. */
function quarterDecades(first: number, n: number): number[] {
	return Array.from({ length: n + 1 }, (_, i) => Number((10 ** ((first + i) / 4)).toPrecision(4)));
}

describe('edgeTicks', () => {
	it('labels the decades of a log axis', () => {
		const chart = binned('log', quarterDecades(1, 8));
		expect(edgeTicks(chart).map((i) => chart.edges[i])).toEqual([10, 100]);
		// 100 ends the last bin of the second axis.
		expect(edgeTicks(binned('log', quarterDecades(1, 7)))).toEqual([3, 7]);
	});

	it('labels every second decade past six', () => {
		// 10^0.25 to 10^10: stellar and supermassive holes on one axis.
		const chart = binned('log', quarterDecades(1, 39));
		expect(edgeTicks(chart).map((i) => chart.edges[i])).toEqual([100, 1e4, 1e6, 1e8, 1e10]);
	});

	it('labels round values of a linear axis', () => {
		const edges = Array.from({ length: 27 }, (_, i) => Number(((i + 2) * 0.05).toFixed(2)));
		const chart = binned('linear', edges);
		expect(edgeTicks(chart).map((i) => chart.edges[i])).toEqual([0.2, 0.4, 0.6, 0.8, 1, 1.2]);
	});

	it('labels some edges of a log axis with one decade', () => {
		const chart = binned('log', quarterDecades(1, 3));
		expect(edgeTicks(chart)).toEqual([0, 1, 2, 3]);
	});
});

describe('edge and bin text', () => {
	it('writes a power of ten far from 1 as one', () => {
		expect(edgeText('watt', 1e32)).toBe('10³²');
		expect(edgeText('solar_mass', 10)).toBe('10');
	});

	it('writes times with their own unit', () => {
		expect(edgeText('year', 1e6)).toBe('1 Ma');
	});

	it('gives a bin its range and unit', () => {
		expect(binText('watt', 1e31, 1e32)).toContain('W');
	});

	it('reads a bin of solar masses against the Sun', () => {
		const plain = (s: string) => s.replace(/[\u2060\u2066-\u2069]/g, '').replace(/\u00a0/g, ' ');
		expect(plain(binText('solar_mass', 0.55, 0.6))).toBe('0.55–0.6× Sun');
		expect(plain(binText('solar_mass', 1e6, 3.16e6))).toBe('1–3.16 million times the Sun');
	});
});

describe('chart words', () => {
	const compact: CountedChart = {
		key: 'x_ray_binary_compact_object',
		labels: ['black-hole', 'unknown'],
		counts: [3, 2]
	};

	it('names the labels of a class in words', () => {
		expect(chartLabel(compact, 'black-hole')).toBe('Black hole');
		expect(chartLabel(compact, 'unknown')).toBe('Unknown');
		const methods = { ...compact, key: 'planet_discovery_method' };
		expect(chartLabel(methods, 'radial velocity')).toBe('Radial velocity');
	});

	it('shows a spectral class as it is', () => {
		const classes = { ...compact, key: 'white_dwarf_class' };
		expect(chartLabel(classes, 'DA')).toBe('DA');
		expect(chartLabel(classes, 'other')).toBe('Other');
	});

	it('explains a class, but not "other"', () => {
		const classes = { ...compact, key: 'white_dwarf_class' };
		expect(chartHint(classes, 'DZ')).toMatch(/^White dwarf whose spectrum/);
		expect(chartHint(classes, 'other')).toBeUndefined();
		expect(chartHint(compact, 'unknown')).toMatch(/not known/);
		const opacity = { ...compact, key: 'nebula_opacity_class' };
		expect(chartHint(opacity, '3')).toMatch(/^Class 3 /);
		expect(chartHint({ ...compact, key: 'star_system_size' }, '2')).toBeUndefined();
	});

	it('has no title for a key that it does not know', () => {
		expect(chartTitle(compact)).toBe('Compact objects');
		expect(chartTitle({ ...compact, key: 'from_a_newer_export' })).toBeUndefined();
	});
});
