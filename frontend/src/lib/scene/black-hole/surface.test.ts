import { describe, expect, it } from 'vitest';
import { NEUTRON_STAR_KELVIN, NEUTRON_STAR_MASS, NEUTRON_STAR_RADIUS_KM } from './compact';
import { SUN_LUMINANCE } from '#lib/scene/exposure/units.ts';
import { sweptAngle } from './geodesic';
import { blueshiftFactor } from './blueshift';
import { bandLight } from './disk';
import { RS_KM_PER_SOLAR_MASS, shadowRadius } from './hole';
import { SurfaceModel, escapeAngle, surfaceImpact, surfaceLanding, visibleShare } from './surface';

const RS_KM = NEUTRON_STAR_MASS * RS_KM_PER_SOLAR_MASS;
/** The default star's radius, Schwarzschild radii: 2.9. */
const R = NEUTRON_STAR_RADIUS_KM / RS_KM;

describe('the surface of a neutron star', () => {
	it('shows its edge 1.23 times as wide as it is, outside the shadow', () => {
		expect(R).toBeCloseTo(2.902, 3);
		expect(surfaceImpact(R) / R).toBeCloseTo(1.235, 3);
		expect(surfaceImpact(R)).toBeGreaterThan(1.5 * Math.sqrt(3));
		expect(surfaceImpact(1.2)).toBeCloseTo(1.5 * Math.sqrt(3), 12);
	});

	it('shows about three quarters of itself', () => {
		expect(visibleShare(R)).toBeCloseTo(0.763, 3);
		expect(visibleShare(1e6)).toBeCloseTo(0.5, 5);
	});

	it('looks from any distance as wide as the lensed edge', () => {
		expect(shadowRadius(1, R, R)).toBeCloseTo(R, 12);
		expect(shadowRadius(1, 1e9, R)).toBeCloseTo(surfaceImpact(R), 6);
		expect(shadowRadius(1, 1e9, 1)).toBeCloseTo(1.5 * Math.sqrt(3), 6);
	});
});

describe("Beloborodov's approximation against the geodesic", () => {
	// The angle a ray of impact b sweeps from r to infinity.
	const swept = (b: number, r: number) => sweptAngle(1 / (b * b), 1 / r);

	it('sweeps the angle of the geodesic out to infinity within 1%', () => {
		const edge = surfaceImpact(R);
		for (const share of [0.1, 0.4, 0.7, 0.9, 0.99]) {
			const b = share * edge;
			expect(Math.abs(escapeAngle(b, R)! / swept(b, R) - 1)).toBeLessThan(0.01);
		}
	});

	it('lands a ray from a near observer where the geodesic does', () => {
		const edge = surfaceImpact(R);
		for (const observer of [1.01 * R, 3 * R, 50 * R]) {
			for (const share of [0.2, 0.6, 0.95]) {
				const b = share * edge;
				const landing = surfaceLanding(b, observer, R)!;
				const exact = swept(b, R) - swept(b, observer);
				expect(Math.abs(landing.turn - exact)).toBeLessThan(0.01 * swept(b, R));
				const sin = (b * Math.sqrt(1 - 1 / R)) / R;
				expect(landing.cosEmission).toBeCloseTo(Math.sqrt(1 - sin * sin), 12);
			}
		}
	});

	it('misses past the edge, and grazes the surface at it', () => {
		expect(surfaceLanding(surfaceImpact(R) * 1.001, 50 * R, R)).toBeNull();
		expect(surfaceLanding(surfaceImpact(R) * 0.99999, 1e9, R)!.cosEmission).toBeLessThan(0.01);
	});
});

describe('SurfaceModel', () => {
	const model = (kelvin = NEUTRON_STAR_KELVIN) =>
		new SurfaceModel(NEUTRON_STAR_RADIUS_KM, RS_KM, kelvin);

	it('is far fainter than any star at the defaults', () => {
		expect(model().absMag).toBeGreaterThan(21.5);
		expect(model().absMag).toBeLessThan(23);
	});

	it('brightens as its temperature in the optical, and stays blue-white', () => {
		expect(model(4e5).absMag - model(2e5).absMag).toBeCloseTo(-2.5 * Math.log10(2), 1);
		expect(model().far.colour[2]).toBe(1);
		expect(model().far.colour[0]).toBeGreaterThan(0.3);
	});

	it('has a luminance far over the Sun’s, which goes as its temperature', () => {
		expect(model().far.luminance).toBeGreaterThan(100 * SUN_LUMINANCE);
		const ratio = model(4e5).far.luminance / model(2e5).far.luminance;
		// Rayleigh–Jeans, which the G band nears from above.
		expect(ratio).toBeGreaterThan(2);
		expect(ratio).toBeLessThan(2.1);
	});

	it('looks to a near static observer as a black body hotter by the blueshift', () => {
		const cool = model(5000);
		const r = 2 * R;
		const g = blueshiftFactor(r);
		const seen = cool.seenFrom(r);
		const hot = model(5000 * g);
		expect(seen.colour).toEqual(hot.far.colour);
		expect(seen.luminance / hot.far.luminance).toBeCloseTo(1, 9);
		expect(seen.level / cool.far.level).toBeCloseTo(bandLight(5000 * g) / bandLight(5000), 9);
		const far = cool.seenFrom(1e12);
		expect(far.level).toBeCloseTo(cool.far.level, 6);
		far.colour.forEach((c, k) => expect(c).toBeCloseTo(cool.far.colour[k], 9));
	});
});
