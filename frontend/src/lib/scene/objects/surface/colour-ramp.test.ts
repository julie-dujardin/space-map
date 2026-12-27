import { describe, expect, it } from 'vitest';
import { bakeRamp, RAMP_SIZE, rampColour } from './colour-ramp';

const scale = {
	stops: [
		[-8, '#000000'],
		[0, '#204060'],
		[12, '#ffffff']
	]
} as const;

describe('rampColour', () => {
	it('gives a stop its colour, and goes linearly between two', () => {
		expect(rampColour(scale, 0)).toEqual([0x20, 0x40, 0x60]);
		expect(rampColour(scale, -4)).toEqual([0x10, 0x20, 0x30]);
	});

	it('stays flat past the ends', () => {
		expect(rampColour(scale, -20)).toEqual([0, 0, 0]);
		expect(rampColour(scale, 40)).toEqual([255, 255, 255]);
	});
});

it('bakes the ends of the scale into the end texels', () => {
	const ramp = bakeRamp(scale);
	expect([...ramp.slice(0, 4)]).toEqual([0, 0, 0, 255]);
	expect([...ramp.slice((RAMP_SIZE - 1) * 4)]).toEqual([255, 255, 255, 255]);
});
