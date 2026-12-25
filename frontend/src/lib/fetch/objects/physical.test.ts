/** The figures that more than one panel reads off a body. */

import { describe, expect, it } from 'vitest';
import type { GlobalObjectData } from './object-data';
import type { OrbitalElements } from '#lib/types/objects.ts';
import { meanRadiusKm, orbitalPeriodDays } from './physical';

const body = (fields: Partial<GlobalObjectData>) =>
	({ id: 'spkid-120050000', type: 'moon', ...fields }) as GlobalObjectData;

describe('meanRadiusKm', () => {
	it('averages the axes of the radii', () => {
		expect(meanRadiusKm(body({ radii: { a: 3, b: 2, c: 1 } }))).toBe(2);
	});

	it('halves the SBDB diameter when there are no radii', () => {
		expect(meanRadiusKm(body({ sbdb: { diameter: 192 } }))).toBe(96);
	});

	it('is null with neither', () => {
		expect(meanRadiusKm(body({}))).toBeNull();
	});
});

describe('orbitalPeriodDays', () => {
	const elements = (n: number, e: number) => ({ n, e }) as OrbitalElements;

	it('takes the published period of each source before the elements', () => {
		const osculating = elements(1, 0);
		expect(orbitalPeriodDays(body({ orbital_period_days: 365.256 }), osculating)).toBe(365.256);
		expect(orbitalPeriodDays(body({ sbdb: { per_y: 2 } }), osculating)).toBe(730.5);
		expect(
			orbitalPeriodDays(
				body({ celestrak: { period: 90 } as GlobalObjectData['celestrak'] }),
				osculating
			)
		).toBe(0.0625);
	});

	it('reads the mean motion of the elements, else of the exported orbit', () => {
		const exported = body({ orbit: { n: 2, e: 0 } as GlobalObjectData['orbit'] });
		expect(orbitalPeriodDays(exported, elements(1, 0.1))).toBe(360);
		expect(orbitalPeriodDays(exported)).toBe(180);
		expect(orbitalPeriodDays(null, elements(1, 0.1))).toBe(360);
	});

	it('is null on an open orbit and without one', () => {
		expect(orbitalPeriodDays(body({}), elements(1, 1.2))).toBeNull();
		expect(orbitalPeriodDays(body({}), elements(0, 1))).toBeNull();
		expect(orbitalPeriodDays(body({}))).toBeNull();
	});
});
