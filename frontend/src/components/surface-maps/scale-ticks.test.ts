import { describe, expect, it } from 'vitest';
import { scaleTicks } from './scale-ticks';

describe('scaleTicks', () => {
	const ticks = (low: number, high: number) =>
		scaleTicks({
			stops: [
				[low, '#000000'],
				[high, '#ffffff']
			]
		}).map(({ value }) => value);

	it('puts round values between the ends, and none on their labels', () => {
		expect(ticks(-8, 21)).toEqual([-8, 0, 10, 21]);
		expect(ticks(0.35, 0.94)).toEqual([0.35, 0.6, 0.8, 0.94]);
	});
});
