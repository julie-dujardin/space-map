import { describe, expect, it } from 'vitest';
import { scale, type Vec3 } from '#lib/math/travel/index.ts';
import { EARTH_OBLIQUITY_DEG, KM_PER_PC } from '#lib/math/units.ts';
import {
	cosmicReach,
	EVENT_HORIZON_KM,
	inLocalGroup,
	LOCAL_GROUP_BARYCENTRE_KM,
	LOCAL_GROUP_R0_KM
} from './cosmic-reach';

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
const LMC = at(80.89, -69.76, 0.05);
const M81 = at(148.888, 69.065, 3.6);
const M87 = at(187.706, 12.391, 16.5);

describe('the Local Group', () => {
	it('has its barycentre 0.43 Mpc from us, toward M31', () => {
		const norm = Math.hypot(...LOCAL_GROUP_BARYCENTRE_KM);
		expect(norm / MPC).toBeCloseTo(0.43, 6);
		const toM31 = Math.hypot(...M31);
		const cos = LOCAL_GROUP_BARYCENTRE_KM.reduce((s, v, i) => s + v * M31[i], 0) / (norm * toM31);
		expect(cos).toBeCloseTo(1, 9);
	});

	it('holds the Milky Way, its satellites and M31, and not M81', () => {
		expect(LOCAL_GROUP_R0_KM / MPC).toBeCloseTo(0.91, 9);
		for (const place of [SUN, LMC, M31]) expect(inLocalGroup(place)).toBe(true);
		expect(inLocalGroup(M81)).toBe(false);
	});

	it('ends at the zero-velocity surface, measured from the barycentre', () => {
		// Half a megaparsec away from M31 is farther from the barycentre than R0.
		const away = at(10.6847 + 180, -41.2687, 0.5);
		expect(inLocalGroup(away)).toBe(false);
		expect(inLocalGroup(at(10.6847, 41.2687, 1.3))).toBe(true);
	});
});

describe('the event horizon', () => {
	it('is about 4.62 Gpc comoving under the cosmology that places the galaxies', () => {
		expect(EVENT_HORIZON_KM / MPC).toBeGreaterThan(4610);
		expect(EVENT_HORIZON_KM / MPC).toBeLessThan(4630);
	});
});

describe('cosmicReach', () => {
	it('prices a trip that stays in the Local Group', () => {
		expect(cosmicReach(SUN, M31)).toBe('bound');
		expect(cosmicReach(null, M31)).toBe('bound');
		expect(cosmicReach(LMC, M31)).toBe('bound');
	});

	it('refuses a trip with either end out in the Hubble flow', () => {
		expect(cosmicReach(SUN, M81)).toBe('receding');
		expect(cosmicReach(M87, null)).toBe('receding');
		expect(cosmicReach(M81, M87)).toBe('receding');
	});

	it('says nothing ever arrives past the event horizon, wherever the trip starts', () => {
		expect(cosmicReach(SUN, at(0, 0, 4700))).toBe('beyond-horizon');
		expect(cosmicReach(SUN, at(0, 0, 4500))).toBe('receding');
		// Each 3 Gpc out, on opposite sides of the sky.
		expect(cosmicReach(at(0, 0, 3000), at(180, 0, 3000))).toBe('beyond-horizon');
	});
});
