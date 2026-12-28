import { describe, expect, it } from 'vitest';
import type { ObservatoryIndex, ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
import { allTelescopesPlot, collectorOf, telescopePlot } from './telescope-plot.ts';

function telescope(
	name: string,
	first_light: string | undefined,
	aperture_m: number | undefined,
	rest: Partial<ObservatoryPlace> = {}
): ObservatoryPlace {
	return { name, type: 'telescope', kind: 'optical', first_light, aperture_m, ...rest };
}

const index: ObservatoryIndex = {
	places: {
		old: telescope('Old', '1845', 9),
		hale: telescope('Hale', '1949-01-26', 5.08),
		mayall: telescope('Mayall', '1973-02-27', 4),
		bta: telescope('BTA-6', '1975', 6.05),
		undated: telescope('Undated', undefined, 8),
		dish: telescope('Dish', '1963-11', 305, { kind: 'radio' }),
		flash: telescope('Flash', '2004', 17, { kind: 'gamma-ray' })
	},
	objects: {}
};

describe('collectorOf', () => {
	it('tells mirrors from dishes, by the light for a solar telescope', () => {
		expect(collectorOf({ kind: 'optical' })).toBe('mirror');
		expect(collectorOf({ kind: 'radar', light: ['radio'] })).toBe('dish');
		expect(collectorOf({ kind: 'solar', light: ['visible'] })).toBe('mirror');
		expect(collectorOf({ kind: 'solar', light: ['millimetre', 'radio'] })).toBe('dish');
		expect(collectorOf({ kind: 'neutrino' })).toBeNull();
		expect(collectorOf({})).toBeNull();
	});
});

describe('telescopePlot', () => {
	it('draws the telescopes of the same kind and the largest of each time', () => {
		const plot = telescopePlot(index, 'mayall')!;
		expect(plot.data.points.map((p) => p.name)).toEqual(['Hale', 'Mayall', 'BTA-6']);
		expect(plot.steps!.map((s) => s.y)).toEqual([5.08, 6.05]);
		expect(plot.data.named.map((p) => [p.name, p.own])).toEqual([
			['Mayall', true],
			['Hale', false],
			['BTA-6', false]
		]);
		expect(plot.data.points[1].x).toBeCloseTo(1973 + 1 / 12);
	});

	it('names a telescope that was the largest only once', () => {
		expect(telescopePlot(index, 'bta')!.data.named.map((p) => p.name)).toEqual(['BTA-6', 'Hale']);
	});

	it('has no plot without a size, a date in its years or a collector', () => {
		for (const id of ['undated', 'old', 'flash', 'nowhere'])
			expect(telescopePlot(index, id)).toBeNull();
	});
});

it('keeps mirrors and dishes apart in the plot of all telescopes', () => {
	const { points, lit } = allTelescopesPlot(index).data;
	expect(lit).toBe(4);
	expect(new Set(points.map((p) => p.colour)).size).toBe(2);
});
