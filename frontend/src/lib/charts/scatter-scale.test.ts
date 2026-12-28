/** The log axes of the scatter plots, and the names beside their points. */

import { describe, expect, it } from 'vitest';
import { logDomain, logExtent, logTicks, placeLabels, powerOfTenLabel } from './scatter-scale';

describe('logDomain', () => {
	it('keeps the pad clear of points at each end', () => {
		const extent = logExtent([4100, 0.02, 3]);
		expect(extent).toEqual([0.02, 4100]);
		const [lo, hi] = logDomain(extent, 200);
		const px = (v: number) => (200 * Math.log10(v / lo)) / Math.log10(hi / lo);
		expect(px(0.02)).toBeCloseTo(12);
		expect(px(4100)).toBeCloseTo(188);
	});

	it('gives one value a decade at each end', () => {
		const [lo, hi] = logDomain(logExtent([5]), 200);
		expect(lo).toBeCloseTo(0.5);
		expect(hi).toBeCloseTo(50);
	});
});

describe('logTicks', () => {
	it('puts a tick on every decade', () => {
		expect(logTicks([0.05, 2000])).toEqual([0.1, 1, 10, 100, 1000]);
	});

	it('keeps every second decade on a long axis', () => {
		expect(logTicks([5e-4, 2e5])).toEqual([1e-3, 0.1, 10, 1000, 1e5]);
	});

	it('adds the 2 and the 5 on a short axis', () => {
		expect(logTicks([0.3, 8])).toEqual([0.5, 1, 2, 5]);
	});
});

describe('powerOfTenLabel', () => {
	it('writes a far power of ten as 10ⁿ and leaves the near ones to the digits', () => {
		expect(powerOfTenLabel(1e-3)).toBe('10⁻³');
		expect(powerOfTenLabel(1e5)).toBe('10⁵');
		expect(powerOfTenLabel(100)).toBeNull();
		expect(powerOfTenLabel(2e5)).toBeNull();
	});
});

describe('placeLabels', () => {
	it('names a dot on its right, and a crowded neighbour on its left', () => {
		const labels = placeLabels(
			[
				{ px: 100, py: 50, width: 30 },
				{ px: 92, py: 50, width: 30 }
			],
			300,
			100
		);
		expect(labels[0]).toEqual({ x: 106, y: 50, anchor: 'start' });
		expect(labels[1]).toEqual({ x: 86, y: 50, anchor: 'end' });
	});

	it('keeps a name inside the plot', () => {
		const [label] = placeLabels([{ px: 290, py: 50, width: 30 }], 300, 100);
		expect(label?.anchor).toBe('end');
	});

	it('leaves out a name with no free spot when asked to', () => {
		const crowd = Array.from({ length: 12 }, () => ({ px: 100, py: 50, width: 30 }));
		expect(placeLabels(crowd, 300, 100, { drop: true })).toContain(null);
		expect(placeLabels(crowd, 300, 100)).not.toContain(null);
	});
});
