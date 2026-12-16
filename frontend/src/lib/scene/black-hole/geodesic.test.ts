import { describe, expect, it } from 'vitest';
import { apsis, apsisDeflection, MU, orbitDeflections, shadowAngle, traceRay } from './geodesic';
import { shadowRadius } from './hole';

describe('apsis', () => {
	it('is a root of the orbit cubic', () => {
		for (const e2 of [1e-12, 1e-6, 0.01, 0.1, MU * (1 - 1e-9)]) {
			const u = apsis(e2);
			expect(Math.abs((u * u * (1 - u)) / e2 - 1)).toBeLessThan(1e-7);
		}
	});

	it('reaches the photon sphere on the critical ray', () => {
		expect(apsis(MU)).toBeCloseTo(2 / 3, 12);
	});
});

describe('total deflection', () => {
	it('is 4GM/(c²b) far from the hole', () => {
		for (const b of [1e3, 1e5, 1e8]) {
			const total = 2 * apsisDeflection(1 / (b * b));
			// 2/b in Schwarzschild radii, with the second-order term (15π/16)/b².
			expect(Math.abs(total / (2 / b + (15 * Math.PI) / 16 / (b * b)) - 1)).toBeLessThan(1e-5);
			expect(Math.abs(total / (2 / b) - 1)).toBeLessThan(2 / b);
		}
	});

	it('matches direct integration at moderate b', () => {
		// b in GM/c² and degrees, from a separate numerical integration.
		for (const [bM, deg] of [
			[100, 2.36],
			[20, 13.5],
			[10, 33.8],
			[6, 98.5],
			[5.3, 204]
		]) {
			const b = bM / 2;
			expect((2 * apsisDeflection(1 / (b * b)) * 180) / Math.PI).toBeCloseTo(deg, 0);
		}
	});

	it('diverges as a logarithm at the photon ring', () => {
		// Darwin 1959: −ln(b/b_c − 1) + ln(216(7 − 4√3)) − π.
		const constant = Math.log(216 * (7 - 4 * Math.sqrt(3))) - Math.PI;
		for (const excess of [1e-4, 1e-6, 1e-8]) {
			const b = (Math.sqrt(27) / 2) * (1 + excess);
			const total = 2 * apsisDeflection(1 / (b * b));
			expect(Math.abs(total - (-Math.log(excess) + constant))).toBeLessThan(20 * excess ** 0.5);
		}
	});
});

describe('orbitDeflections', () => {
	it('rejects the critical ray', () => {
		expect(() => orbitDeflections(MU, [0.8])).toThrow(RangeError);
		expect(() => orbitDeflections(MU, [0.3])).toThrow(RangeError);
	});

	it('gives the same values in one gap or in many', () => {
		for (const e2 of [1e-8, 0.05, MU * (1 - 1e-5), MU * (1 + 1e-5), 0.5, 800]) {
			const top = e2 < MU ? apsis(e2) : 1;
			const us = Array.from({ length: 512 }, (_, i) => (top * (i + 1)) / 512);
			const steps = orbitDeflections(e2, us);
			for (const i of [0, 100, 300, 511]) {
				const direct = orbitDeflections(e2, [us[i]], 64)[0];
				expect(Math.abs(steps[i] - direct)).toBeLessThan(1e-11 + 1e-9 * Math.abs(direct));
			}
		}
	});

	it('is continuous across the critical ray below the photon sphere', () => {
		const below = orbitDeflections(MU * (1 - 1e-9), [0.3], 16)[0];
		const above = orbitDeflections(MU * (1 + 1e-9), [0.3], 16)[0];
		expect(Math.abs(below - above)).toBeLessThan(1e-7);
	});
});

describe('traceRay', () => {
	it('has a finite bend on the critical ray that leaves', () => {
		for (const [r, psi] of [
			[3, (3 * Math.PI) / 4],
			[2, Math.PI - shadowAngle(2)],
			[4, Math.PI - shadowAngle(4)]
		]) {
			const { captured, bend } = traceRay(r, psi);
			expect(captured).toBe(false);
			expect(Math.abs(bend - traceRay(r, psi + 1e-7).bend)).toBeLessThan(1e-6);
			expect(Math.abs(bend - traceRay(r, psi - 1e-7).bend)).toBeLessThan(1e-6);
		}
	});

	it('has the static observer’s shadow edge', () => {
		for (const r of [1.01, 1.2, 1.5, 2, 3, 10, 1e3, 1e6]) {
			// sin θ = (√27/2)(1/r)√(1 − 1/r)
			const sin = (Math.sqrt(27) / 2 / r) * Math.sqrt(1 - 1 / r);
			expect(Math.sin(shadowAngle(r))).toBeCloseTo(Math.min(sin, 1), 9);
			const edge = shadowAngle(r);
			if (r === 1.5) continue;
			expect(traceRay(r, edge * (1 - 1e-6)).captured).toBe(true);
			expect(traceRay(r, edge * (1 + 1e-6)).captured).toBe(false);
		}
	});

	it('gives the sphere as wide as the shadow, up to the camera’s distance', () => {
		for (const r of [1.5, 2, 3, 10, 1e3, 1e6]) {
			expect(shadowRadius(2, 2 * r) / (2 * r)).toBeCloseTo(Math.sin(shadowAngle(r)), 9);
		}
		expect(shadowRadius(2, 2.4)).toBe(2.4);
		expect(shadowRadius(2, 2e9) / 2).toBeCloseTo(Math.sqrt(27) / 2, 6);
	});

	it('puts the shadow edge at 90° on the photon sphere', () => {
		expect(shadowAngle(1.5)).toBeCloseTo(Math.PI / 2, 7);
		expect(traceRay(1.5, Math.PI / 2 - 1e-3).captured).toBe(true);
		expect(traceRay(1.5, Math.PI / 2 + 1e-3).captured).toBe(false);
	});

	it('bends by cot(ψ/2)/r far from the hole', () => {
		for (const r of [1e4, 1e6]) {
			for (const psi of [1e-2, 0.3, 1.5, 2.5, 3.1]) {
				const { bend } = traceRay(r, psi);
				expect(Math.abs(bend * r * Math.tan(psi / 2) - 1)).toBeLessThan(5 / (r * Math.sin(psi)));
			}
		}
	});

	it('is continuous where the view ray is at its own apsis', () => {
		for (const r of [1.6, 3, 50]) {
			const a = traceRay(r, Math.PI / 2 - 1e-7).bend;
			const b = traceRay(r, Math.PI / 2 + 1e-7).bend;
			expect(Math.abs(a - b)).toBeLessThan(1e-5);
		}
	});

	it('does not bend a radial ray that leaves', () => {
		expect(traceRay(1.2, Math.PI).captured).toBe(false);
		expect(Math.abs(traceRay(1.2, Math.PI).bend)).toBeLessThan(1e-12);
		expect(Math.abs(traceRay(1.2, Math.PI - 1e-9).bend)).toBeLessThan(1e-8);
		expect(traceRay(5, 0).captured).toBe(true);
	});

	it('sees the whole sky in a cone overhead near the horizon', () => {
		// A ray just off the shadow edge winds; one half way to the zenith does not.
		const edge = shadowAngle(1.01);
		expect(edge).toBeGreaterThan((160 * Math.PI) / 180);
		expect(traceRay(1.01, edge + 1e-9).bend).toBeGreaterThan(Math.PI);
		const mid = traceRay(1.01, (edge + Math.PI) / 2).bend;
		expect(mid).toBeGreaterThan(0);
		expect(mid).toBeLessThan(Math.PI / 2);
	});
});
