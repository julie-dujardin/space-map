import { describe, expect, it } from 'vitest';
import { scaleTicks } from './scale-ticks';

describe('scaleTicks', () => {
	const ticks = (low: number, high: number, log?: true) =>
		scaleTicks({
			log,
			stops: [
				[low, '#000000'],
				[high, '#ffffff']
			]
		}).map(({ value }) => value);

	it('puts round values between the ends, and none on their labels', () => {
		expect(ticks(-8, 21)).toEqual([-8, 0, 10, 21]);
		expect(ticks(0.35, 0.94)).toEqual([0.35, 0.6, 0.8, 0.94]);
		expect(ticks(0.025, 0.15)).toEqual([0.025, 0.1, 0.15]);
	});

	it('puts powers of ten on a log scale', () => {
		expect(ticks(1, 300, true)).toEqual([1, 10, 100, 300]);
		expect(ticks(0.5, 300, true)).toEqual([0.5, 10, 300]);
	});
});
