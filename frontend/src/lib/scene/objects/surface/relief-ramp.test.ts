import { expect, it } from 'vitest';
import { MAP, chartSinLatitude } from '#lib/scene/lod/tile-window.ts';
import { datumTerms } from './colour-ramp';
import { DATUM_GLSL } from './relief-ramp';
import { runGlsl } from './test-helpers';

it('has the radius of a datum in GLSL as on the flat map, and none without a datum', () => {
	const { datumRadius } = runGlsl(DATUM_GLSL);
	const [radius, bulge] = datumTerms({ equatorial_radius_km: 482, polar_radius_km: 446 });
	// The equator, a mid latitude and the north pole.
	for (const v of [0.5, 0.75, 1]) {
		const sinLat = chartSinLatitude(MAP, 0.5, 1 - v);
		const want = radius / Math.sqrt(1 + bulge * sinLat ** 2);
		expect(datumRadius([radius, bulge], v)).toBeCloseTo(want, 9);
		expect(datumRadius(datumTerms(undefined), v)).toBe(0);
	}
	expect(datumRadius([radius, bulge], 1)).toBeCloseTo(446, 9);
});
