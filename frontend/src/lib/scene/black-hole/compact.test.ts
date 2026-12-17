import { describe, expect, it, vi } from 'vitest';
import { tableRow, valueColumns } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import {
	NEUTRON_STAR_KELVIN,
	NEUTRON_STAR_MASS,
	NEUTRON_STAR_RADIUS_KM,
	isLensClass,
	isNeutronStar,
	isRemnantClass,
	lensRsKm,
	neutronStar
} from './compact';
import { RS_KM_PER_SOLAR_MASS } from './hole';

/** The held-star values of the System rows that the tests give. */
const systemStars = vi.hoisted(() => new Map<object, { mass: number; assumed: string[] }>());
vi.mock('#lib/fetch/extrasolar/systems.ts', async (original) => ({
	...(await original<object>()),
	systemNode: (record: object) =>
		systemStars.has(record) ? { star: systemStars.get(record) } : null
}));

/** A record of class `cls` at home in `home`, with a Pulsar timing row of `timing`. */
function record(
	cls: string,
	timing: Record<string, number | string> | null = {},
	home = 'pulsar-timing'
): ExtrasolarRecord {
	const rows = new Map();
	if (timing) rows.set('pulsar-timing', tableRow('pulsar-timing', 7, valueColumns(timing)));
	return { id: 7, home, metadata: { class: cls }, rows } as unknown as ExtrasolarRecord;
}

describe('isNeutronStar', () => {
	it('takes pulsars, magnetars and neutron stars by their class', () => {
		for (const cls of ['pulsar', 'magnetar', 'neutron star']) {
			expect(isNeutronStar(record(cls))).toBe(true);
			expect(isNeutronStar(record(cls, null, 'point-source'))).toBe(true);
		}
		for (const cls of ['star', 'black hole', 'white dwarf', 'X-ray binary', 'compact object']) {
			expect(isNeutronStar(record(cls))).toBe(false);
		}
	});

	it('draws a binary pulsar as its pulsar only with no optical counterpart', () => {
		expect(isNeutronStar(record('binary pulsar'))).toBe(true);
		expect(isNeutronStar(record('binary pulsar', {}, 'point-source'))).toBe(false);
	});
});

describe('isRemnantClass', () => {
	it('names the remnants, the compact object of unknown kind among them', () => {
		for (const cls of ['black hole', 'neutron star', 'pulsar', 'magnetar', 'white dwarf']) {
			expect(isRemnantClass(cls)).toBe(true);
		}
		expect(isRemnantClass('compact object')).toBe(true);
		expect(isRemnantClass('star')).toBe(false);
		expect(isRemnantClass(null)).toBe(false);
	});
});

describe('neutronStar', () => {
	it('takes the class defaults where the export gives no value', () => {
		expect(neutronStar(record('pulsar', null))).toEqual({
			mass: NEUTRON_STAR_MASS,
			radiusKm: NEUTRON_STAR_RADIUS_KM,
			drawnKm: NEUTRON_STAR_RADIUS_KM,
			kelvin: NEUTRON_STAR_KELVIN,
			imageKm: expect.closeTo(14.822, 3),
			defaults: ['mass', 'radius', 'surface_temperature'],
			massAssumed: false,
			estimated: false,
			massRow: null,
			timing: null
		});
		expect(neutronStar(record('star'))).toBeUndefined();
	});

	it('reads the measured values of its Pulsar timing row', () => {
		const star = neutronStar(
			record('pulsar', {
				mass: 1.44,
				radius: 13,
				surface_temperature: 4e5,
				surface_temperature_basis: 'measured'
			})
		)!;
		expect(star.mass).toBeCloseTo(1.44, 6);
		expect(star.radiusKm).toBe(13);
		expect(star.kelvin).toBe(4e5);
		expect(star.defaults).toEqual([]);
		expect(star.estimated).toBe(false);
	});

	it('marks a temperature from the age estimated', () => {
		const star = neutronStar(
			record('pulsar', { surface_temperature: 3e5, surface_temperature_basis: 'age' })
		)!;
		expect(star.kelvin).toBe(3e5);
		expect(star.defaults).toEqual(['mass', 'radius']);
		expect(star.estimated).toBe(true);
	});

	it("takes a held star's measured System-row mass over its timing mass", () => {
		const held = record('neutron star', { mass: 1.3 }, 'system');
		systemStars.set(held, { mass: 1.8, assumed: [] });
		expect(neutronStar(held)).toMatchObject({ mass: 1.8, massRow: 'system' });
		expect(neutronStar(held)!.massAssumed).toBe(false);
	});

	it('takes a measured timing mass over a System-row mass that a rule fills', () => {
		const held = record('neutron star', { mass: 1.25 }, 'system');
		systemStars.set(held, { mass: 1.8, assumed: ['mass'] });
		expect(neutronStar(held)).toMatchObject({ mass: 1.25, massRow: 'timing' });
		expect(neutronStar(held)!.massAssumed).toBe(false);
		const untimed = record('neutron star', null, 'system');
		systemStars.set(untimed, { mass: 1.8, assumed: ['mass'] });
		expect(neutronStar(untimed)).toMatchObject({ mass: 1.8, massRow: 'system' });
		expect(neutronStar(untimed)!.massAssumed).toBe(true);
	});

	it("reads the Pulsar timing row it is given, as a held star reads its point's", () => {
		const held = record('pulsar', null, 'system');
		const point = record('binary star', { mass: 1.5, surface_temperature: 2e5 });
		const timing = point.rows.get('pulsar-timing')!;
		expect(neutronStar(held)!.defaults).toEqual(['mass', 'radius', 'surface_temperature']);
		const star = neutronStar(held, timing)!;
		expect(star).toMatchObject({ mass: 1.5, kelvin: 2e5, massRow: 'timing', timing });
		expect(star.defaults).toEqual(['radius']);
	});

	it('draws a radius inside the photon sphere at the photon sphere', () => {
		const heavy = neutronStar(record('pulsar', { mass: 4.5, radius: 12 }))!;
		const rsKm = 4.5 * RS_KM_PER_SOLAR_MASS;
		expect(heavy.radiusKm).toBe(12);
		expect(heavy.drawnKm).toBeCloseTo(1.5 * rsKm, 9);
		expect(Number.isFinite(heavy.imageKm)).toBe(true);
		expect(heavy.imageKm).toBeCloseTo(1.5 * Math.sqrt(3) * rsKm, 9);
	});
});

describe('isLensClass', () => {
	it('names the black holes and the neutron stars', () => {
		for (const cls of ['black hole', 'neutron star', 'pulsar', 'magnetar']) {
			expect(isLensClass(cls)).toBe(true);
		}
		for (const cls of ['white dwarf', 'compact object', 'star', null]) {
			expect(isLensClass(cls)).toBe(false);
		}
	});
});

describe('lensRsKm', () => {
	it('gives a neutron star the Schwarzschild radius of its mass', () => {
		expect(lensRsKm(record('pulsar', { mass: 2 }))).toBeCloseTo(2 * RS_KM_PER_SOLAR_MASS, 5);
		expect(lensRsKm(record('pulsar', null))).toBeCloseTo(
			NEUTRON_STAR_MASS * RS_KM_PER_SOLAR_MASS,
			9
		);
		expect(lensRsKm(record('star'))).toBeUndefined();
	});
});
