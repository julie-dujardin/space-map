import { describe, expect, it } from 'vitest';
import { orbitPlacement } from '#lib/fetch/extrasolar/systems.ts';
import { placementText } from './placement';

const orbit = (...assumed: string[]) => ({ assumed, computed: [] as string[], eccentricity: 0 });

describe('the placement of a pair on its orbit', () => {
	it('is measured with an assumed orientation on the sky alone', () => {
		expect(orbitPlacement(orbit())).toBe('measured');
		expect(orbitPlacement(orbit('node', 'arg_periastron', 'eccentricity'))).toBe('measured');
	});

	it('is partial where its phase, inclination or masses are assumed', () => {
		for (const name of ['epoch', 'inclination', 'masses']) {
			expect(orbitPlacement(orbit(name, 'node'))).toBe('partial');
		}
	});

	it('is illustrative with no measured period', () => {
		expect(orbitPlacement(orbit('period', 'epoch'))).toBe('illustrative');
	});

	it('says what is assumed', () => {
		expect(placementText(orbit())).toBe(
			'The two bodies are placed on their orbit from its measured elements.'
		);
		expect(placementText(orbit('node', 'epoch', 'eccentricity'))).toBe(
			'The two bodies are placed on their orbit from its measured elements.' +
				' Assumed: the position along the orbit and the orientation on the sky.'
		);
		const kepler = { ...orbit('epoch'), computed: ['semi_major_axis'] };
		expect(placementText(kepler)).toBe(
			'The distance between the two bodies is estimated from their orbital period.' +
				' Assumed: the position along the orbit.'
		);
		expect(placementText(orbit('period', 'node'))).toMatch(/^The orbital period of this pair/);
	});

	it('sums up a long list of assumed values', () => {
		const kepler = {
			...orbit('inclination', 'masses', 'arg_periastron', 'node'),
			computed: ['semi_major_axis'],
			eccentricity: 0.3
		};
		expect(placementText(kepler)).toBe(
			'The distance between the two bodies is estimated from their orbital period.' +
				' Most of the rest of the orbit is assumed.'
		);
	});

	it('discloses a guessed periastron only when it affects the orbit', () => {
		const eccentric = { ...orbit('arg_periastron'), eccentricity: 0.3 };
		expect(orbitPlacement(eccentric)).toBe('partial');
		expect(placementText(eccentric)).toContain('the orientation of periastron');
		expect(placementText(orbit('arg_periastron'))).not.toContain('periastron');
	});
});
