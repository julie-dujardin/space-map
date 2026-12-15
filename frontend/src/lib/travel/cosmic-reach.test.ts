import { describe, expect, it } from 'vitest';
import { scale, type Vec3 } from '#lib/math/travel/index.ts';
import { EARTH_OBLIQUITY_DEG, KM_PER_PC } from '#lib/math/units.ts';
import { cosmicReach, EVENT_HORIZON_KM } from './cosmic-reach';

const MPC = 1e6 * KM_PER_PC;
const SUN: Vec3 = [0, 0, 0];

/** A place on the sky at `mpc`, km on the ecliptic axes of J2000. */
function at(raDeg: number, decDeg: number, mpc: number): Vec3 {
	const ra = (raDeg * Math.PI) / 180;
	const dec = (decDeg * Math.PI) / 180;
	const obl = (EARTH_OBLIQUITY_DEG * Math.PI) / 180;
	const [x, y, z] = [Math.cos(dec) * Math.cos(ra), Math.cos(dec) * Math.sin(ra), Math.sin(dec)];
	const eq: Vec3 = [
		x,
		y * Math.cos(obl) + z * Math.sin(obl),
		-y * Math.sin(obl) + z * Math.cos(obl)
	];
	return scale(eq, mpc * MPC);
}

const M31 = at(10.6847, 41.2687, 0.78);
const M81 = at(148.888, 69.065, 3.6);
const M82 = at(148.968, 69.68, 3.6);
const M87 = at(187.706, 12.391, 16.5);

describe('the event horizon', () => {
	it('is about 4.62 Gpc comoving under the cosmology that places the galaxies', () => {
		expect(EVENT_HORIZON_KM / MPC).toBeGreaterThan(4610);
		expect(EVENT_HORIZON_KM / MPC).toBeLessThan(4630);
	});
});

describe('cosmicReach', () => {
	it('prices a trip inside one group or cluster of galaxies', () => {
		expect(cosmicReach(SUN, M31, true)).toBe('bound');
		expect(cosmicReach(null, M31, true)).toBe('bound');
		expect(cosmicReach(M81, M82, true)).toBe('bound');
	});

	it('refuses a trip between groups', () => {
		expect(cosmicReach(SUN, M81, false)).toBe('receding');
		expect(cosmicReach(M87, null, false)).toBe('receding');
		expect(cosmicReach(M81, M82, false)).toBe('receding');
	});

	it('says nothing ever arrives past the event horizon, wherever the trip starts', () => {
		expect(cosmicReach(SUN, at(0, 0, 4700), false)).toBe('beyond-horizon');
		expect(cosmicReach(SUN, at(0, 0, 4500), false)).toBe('receding');
		// Each 3 Gpc out, on opposite sides of the sky.
		expect(cosmicReach(at(0, 0, 3000), at(180, 0, 3000), false)).toBe('beyond-horizon');
	});
});
