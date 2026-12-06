import { describe, expect, it } from 'vitest';
import { traceRay } from './geodesic';
import { einsteinAngle, pointLens } from './point-lens';

describe('pointLens', () => {
	it('solves the lens equation β = θ − θE²/θ for both images', () => {
		for (const [beta, thetaE] of [
			[1e-3, 2e-3],
			[0.02, 1e-3],
			[1e-6, 1e-3]
		]) {
			for (const theta of pointLens(beta, thetaE).theta) {
				expect(Math.abs(theta - (thetaE * thetaE) / theta - beta)).toBeLessThan(1e-12);
			}
		}
	});

	it('has the textbook magnifications', () => {
		for (const u of [0.01, 0.5, 1, 3, 50]) {
			const { magnification } = pointLens(u * 1e-3, 1e-3);
			const total = (u * u + 2) / (u * Math.sqrt(u * u + 4));
			expect(magnification[0] + magnification[1]).toBeCloseTo(total, 9);
			expect(magnification[0] - magnification[1]).toBeCloseTo(1, 9);
		}
		// 1.34 at one Einstein angle.
		const one = pointLens(1e-3, 1e-3).magnification;
		expect(one[0] + one[1]).toBeCloseTo(3 / Math.sqrt(5), 12);
	});

	it('is ½ ± (β² + 2θE²) / (2β√(β² + 4θE²)) in magnitude', () => {
		const thetaE = 1e-3;
		for (const u of [1e-3, 0.03, 0.4, 1, 2.5, 8]) {
			const beta = u * thetaE;
			const mean = (beta * beta + 2 * thetaE * thetaE) / (2 * beta * Math.hypot(beta, 2 * thetaE));
			const { magnification } = pointLens(beta, thetaE);
			expect(Math.abs(magnification[0] / (mean + 0.5) - 1)).toBeLessThan(1e-12);
			expect(Math.abs(magnification[1] / (mean - 0.5) - 1)).toBeLessThan(1e-9);
		}
	});

	it('holds in float32 from 1e-7 to 1e7 Einstein angles', () => {
		const f = Math.fround;
		// bhPointLens, each operation rounded as the shader rounds it.
		const shader = (beta: number, thetaE: number) => {
			const ring = f(thetaE * thetaE);
			const root = f(Math.sqrt(f(f(beta * beta) + f(4 * ring))));
			const sum = f(beta + root);
			const theta = [f(0.5 * sum), f(f(-2 * ring) / sum)];
			const p = f(ring / f(theta[0] * theta[0]));
			const q = f(f(theta[1] * theta[1]) / ring);
			return [...theta, f(theta[0] / f(beta * f(1 + p))), f(f(-theta[1] * q) / f(beta * f(1 + q)))];
		};
		for (const thetaE of [1e-3, 1e-7]) {
			for (let exponent = -7; exponent <= 7; exponent += 0.5) {
				const beta = f(f(thetaE) * 10 ** exponent);
				const want = pointLens(beta, f(thetaE));
				shader(beta, f(thetaE)).forEach((got, k) => {
					const exact = [...want.theta, ...want.magnification][k];
					expect(Math.abs(got / exact - 1)).toBeLessThan(1e-6);
				});
			}
		}
	});

	it('keeps a faint secondary image far from the lens', () => {
		const { theta, magnification } = pointLens(1, 1e-4);
		expect(theta[1]).toBeCloseTo(-1e-8, 14);
		expect(magnification[1] / 1e-16).toBeCloseTo(1, 6);
	});

	it('agrees with the geodesic in the weak field', () => {
		// The secondary image passes nearer: its second-order term is 0.3% of θE here.
		const r = 1e8;
		const thetaE = einsteinAngle(r);
		for (const beta of [0.2 * thetaE, thetaE, 5 * thetaE]) {
			const [primary, secondary] = pointLens(beta, thetaE).theta;
			// A source at infinity lies at the image angle less the bend.
			expect(Math.abs(primary - traceRay(r, primary).bend - beta)).toBeLessThan(2e-3 * thetaE);
			expect(Math.abs(secondary + traceRay(r, -secondary).bend - beta)).toBeLessThan(5e-3 * thetaE);
		}
	});
});

describe('einsteinAngle', () => {
	it('is √(2 r_s / D) for a far source and shrinks for a near one', () => {
		expect(einsteinAngle(2.1e6)).toBeCloseTo(9.76e-4, 6);
		expect(einsteinAngle(100, 200)).toBeCloseTo(0.1, 12);
	});
});
