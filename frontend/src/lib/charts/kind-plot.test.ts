/**
 * A kind page's scatter plot greys the background and lights its own family,
 * draws an extra point only when it lights it, and leaves out what it cannot
 * place.
 */

import { describe, expect, it } from 'vitest';
import type { KindPlotFile } from '#lib/fetch/groups/kind-plot.ts';
import { clipSegment, KIND_PLOTS, PLOT_COLOURS, plotPoints, tooltipRows } from './kind-plot';

/** The text without its bidi isolates and with plain spaces. */
const plain = (value: string) =>
	value.replace(new RegExp('[\\u2060\\u2066-\\u2069]', 'g'), '').replace(/\u00a0|\u202f/g, ' ');

/** Three pulsars in the background, one only in `extra`. */
const PULSARS: KindPlotFile = {
	id: [1, 2, 3],
	name: ['PSR A', null, 'PSR C'],
	period: [0.1, 1, 0.003],
	period_derivative: [1e-13, -1e-15, 1e-20],
	family_set: [0, null, 1],
	family_sets: [
		{ published: ['star-magnetar'], estimated: [] },
		{ published: [], estimated: ['star-millisecond-pulsar'] }
	],
	extra: {
		id: [4],
		name: ['PSR D'],
		period: [2],
		period_derivative: [1e-11],
		family_set: [0]
	}
};

describe('plotPoints', () => {
	const config = KIND_PLOTS['pulsar-p-pdot'];

	it('lights the members of a family page over the others', () => {
		const data = plotPoints(PULSARS, config, 'star-magnetar', {});
		expect(data.points.map((p) => [p.id, p.colour, p.top])).toEqual([
			['x-3', PLOT_COLOURS.other, false],
			['x-1', PLOT_COLOURS.lit, true],
			['x-4', PLOT_COLOURS.lit, true]
		]);
		expect(data.lit).toBe(2);
		expect(data.background).toBe(2);
	});

	it('lights an estimated member, and no extra point of another page', () => {
		const data = plotPoints(PULSARS, config, 'star-millisecond-pulsar', {});
		expect(data.points.filter((p) => p.top).map((p) => p.id)).toEqual(['x-3']);
		expect(data.points.map((p) => p.id)).not.toContain('x-4');
	});

	it('draws the background alone on a root page, every point its own', () => {
		const data = plotPoints(PULSARS, config, null, {});
		expect(data.points.map((p) => p.id)).toEqual(['x-1', 'x-3']);
		expect(data.points.every((p) => p.colour === PLOT_COLOURS.lit)).toBe(true);
	});

	it('leaves a negative period derivative off the log axis, and spans the extras', () => {
		const data = plotPoints(PULSARS, config, null, {});
		expect(data.ys).toEqual([1e-13, 1e-20, 1e-11]);
	});
});

describe('the planet plots', () => {
	/** Earth, then a true mass, a minimum mass, an estimated mass, an
	 *  estimated radius and a planet with no radius. */
	const PLANETS: KindPlotFile = {
		id: ['naif-399', 'x-1-b-1', 'x-2-b-1', 'x-3-b-1', 'x-4-b-1', 'x-5-b-1'],
		name: ['Earth', 'b', 'c', 'd', 'e', 'f'],
		mass: [1, 300, 600, 5, 20, 2],
		mass_flag: [0, 0, 1, 2, 0, 0],
		radius: [1, 11, 12, 1.5, 4, null],
		radius_flag: [0, 0, 0, 0, 2, null],
		semi_major_axis: [1, 0.05, 2, 0.1, 0.3, 0.02],
		semi_major_axis_flag: [0, 0, 0, 0, 0, 0],
		family_set: [0, 0, 0, 0, 0, null],
		family_sets: [{ published: ['planet-test-family'], estimated: [] }],
		solar: ['naif-399']
	};

	it('names the Solar System, rings a minimum mass and counts the estimates', () => {
		const data = plotPoints(PLANETS, KIND_PLOTS['planet-mass-radius'], null, {
			'naif-399': 'Terre'
		});
		expect(data.named).toEqual([{ id: 'naif-399', x: 1, y: 1, name: 'Terre', labelled: true }]);
		expect(data.points.map((p) => [p.x, p.y, p.ring])).toEqual([
			[300, 11, false],
			[600, 12, true]
		]);
		expect(data.points[1].colour).toBe(PLOT_COLOURS.minimum);
		expect(data.estimated).toBe(2);
	});

	it('counts only its own estimates on a family page, and a named member as lit', () => {
		const data = plotPoints(PLANETS, KIND_PLOTS['planet-mass-axis'], 'planet-test-family', {});
		expect(data.points.map((p) => [p.x, p.y, p.top])).toEqual([
			[0.02, 2, false],
			[0.05, 300, true],
			[0.3, 20, true],
			[2, 600, true]
		]);
		expect(data.lit).toBe(4);
		expect(data.estimated).toBe(1);
	});

	it('names a minimum mass in the tooltip', () => {
		const [mass] = tooltipRows(KIND_PLOTS['planet-mass-radius'], { x: 600, y: 12, ring: true });
		expect(mass[0]).toBe('Minimum mass');
	});
});

describe('the tooltips', () => {
	const rows = (key: string, x: number, y: number) =>
		tooltipRows(KIND_PLOTS[key], { x, y }).map(([name, value]) => [name, plain(value)]);

	it('name each value without its unit and give the unit with the value', () => {
		expect(rows('pulsar-p-pdot', 0.0014, 1e-20)).toEqual([
			['Spin period', '1.4 ms'],
			['Period derivative', '1×10⁻²⁰']
		]);
		const [teff, mass] = rows('white-dwarf-teff-mass', 12000, 0.8);
		// In kelvin, as its axis.
		expect(teff).toEqual(['Effective temperature', '12,000 K']);
		expect(mass).toEqual(['Mass', '0.8× Sun']);
		expect(rows('black-hole-host-mass', 1.3e11, 4.3e6)).toEqual([
			['Host stellar mass', '130 billion times the Sun'],
			['Black hole mass', '4.3 million times the Sun']
		]);
		expect(rows('nebula-sigma-d', 3.1, 2e-20)[0]).toEqual(['Diameter', '3.1 pc']);
		expect(rows('x-ray-binary-corbet', 3.4, 700)).toEqual([
			['Orbital period', '3.4 d'],
			['Spin period', '11.7 min']
		]);
	});

	it('write a power of ten only on a log axis, isolated for RTL', () => {
		expect(rows('galaxy-colour-magnitude', -20, 0.004)[1]).toEqual(['g − r colour', '0.004']);
		const [, pdot] = tooltipRows(KIND_PLOTS['pulsar-p-pdot'], { x: 1, y: 1e-15 });
		expect(pdot[1]).toMatch(/^\u2066.*\u2069$/);
	});

	it('use no Sun or Earth symbol and no unit in a name', () => {
		for (const config of Object.values(KIND_PLOTS)) {
			for (const [name, value] of tooltipRows(config, { x: 2, y: 2 })) {
				expect(name).not.toMatch(/[☉⊕(]/);
				expect(value).not.toMatch(/[☉⊕]/);
			}
		}
	});
});

describe('the colour–magnitude plot', () => {
	it('keeps the near galaxies and those without a redshift', () => {
		const file: KindPlotFile = {
			id: [1, 2, 3, 4],
			abs_r: [-20, -21, -15, -22],
			g_r: [0.8, 0.7, 0.4, 3.5],
			z: [0.05, 0.3, null, 0.02]
		};
		const data = plotPoints(file, KIND_PLOTS['galaxy-colour-magnitude'], null, {});
		// A colour outside the axis is a wrong survey value.
		expect(data.points.map((p) => p.id)).toEqual(['x-1', 'x-3']);
	});

	it('names its landmarks on every page, in the language of the page where it can', () => {
		const file: KindPlotFile = {
			id: [1],
			abs_r: [-20],
			g_r: [0.8],
			family_set: [0],
			family_sets: [{ published: ['galaxy-spiral'], estimated: [] }],
			landmarks: {
				id: [7, 8],
				name: ['Milky Way', 'Andromeda Galaxy'],
				abs_r: [-21.77, -21.31],
				g_r: [0.682, 0.8]
			}
		};
		const config = KIND_PLOTS['galaxy-colour-magnitude'];
		for (const page of [null, 'galaxy-elliptical']) {
			const data = plotPoints(file, config, page, { 'x-7': 'Voie lactée' });
			expect(data.named).toEqual([
				{ id: 'x-7', x: -21.77, y: 0.682, name: 'Voie lactée', labelled: true },
				{ id: 'x-8', x: -21.31, y: 0.8, name: 'Andromeda Galaxy', labelled: true }
			]);
			// The axes span them; a family page lights none of them.
			expect(Math.min(...data.xs)).toBe(-21.77);
			expect(data.lit).toBe(0);
		}
	});
});

describe('the P–Ṗ lines', () => {
	const [field, age, death] = KIND_PLOTS['pulsar-p-pdot'].lines!();

	it('put 10¹² G and 10⁵ years where Manchester et al. 2005 put them', () => {
		// B = 3.2 × 10¹⁹ (P Ṗ)^½ G and τ = P / 2Ṗ, at P = 1 s.
		expect(field.lines[2].y(1)).toBeCloseTo((1e12 / 3.2e19) ** 2, 30);
		expect(age.lines[1].y(1)).toBeCloseTo(1 / (2 * 1e5 * 365.25 * 86400), 25);
	});

	it('bound the death valley with eqs. 6 and 9 of Chen & Ruderman 1993', () => {
		// Eq. 6 at P = 0.1 s: log B = (49.3 − 7.5) / 4 = 10.45, so B = 2.818 × 10¹⁰ G
		// and Ṗ = (B / 3.2 × 10¹⁹)² / P = 7.757 × 10⁻¹⁸.
		expect(death.lines[0].y(0.1) / 7.757e-18).toBeCloseTo(1, 3);
		// Eq. 9 at P = 1 s: log B = 78 / 7, so B = 1.389 × 10¹¹ G and Ṗ = 1.885 × 10⁻¹⁷.
		expect(death.lines[1].y(1) / 1.885e-17).toBeCloseTo(1, 3);
		expect(death.source?.url).toBe('https://doi.org/10.1086/172129');
	});
});

describe('clipSegment', () => {
	it('keeps the part of a line inside the box', () => {
		expect(clipSegment([-10, 50], [110, 50], 100, 100)).toEqual([
			[0, 50],
			[100, 50]
		]);
	});

	it('drops a line that misses the box', () => {
		expect(clipSegment([-10, -10], [110, -5], 100, 100)).toBeNull();
	});
});
