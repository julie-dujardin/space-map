import { describe, expect, it } from 'vitest';
import { shadowAngle, traceRay } from './geodesic.ts';
import { imageTable, starImages, tableImages } from './image-table.ts';
import { pointLens } from './point-lens.ts';

const RADII = [
	1.01, 1.05, 1.2, 1.45, 1.5, 1.55, 2, 3, 5, 10, 30, 100, 300, 1e3, 3e3, 1e4, 1e5, 1e6
];
const FAR = { table: 1, reach: 1, soft: 0 };

/** Source angles for one radius: spread over the sky, and about the Einstein angle. */
function sources(r: number, count: number): number[] {
	const ring = Math.sqrt(2 / r);
	const out: number[] = [];
	for (let i = 0; i < count; i++) {
		const t = (i + 0.5) / count;
		out.push(t * Math.PI, Math.min(ring * 10 ** (-3 + 5 * t), 0.9999 * Math.PI));
	}
	return out;
}

describe('the images of a far source', () => {
	it('are view rays that leave toward the source', () => {
		for (const r of RADII) {
			for (const beta of sources(r, 6)) {
				const { theta } = starImages(r, beta);
				expect(theta[0] - traceRay(r, theta[0]).bend).toBeCloseTo(beta, 9);
				expect(traceRay(r, theta[1]).bend - theta[1]).toBeCloseTo(beta, 9);
				expect(theta[1]).toBeGreaterThan(shadowAngle(r));
				expect(theta[0]).toBeGreaterThanOrEqual(theta[1]);
			}
		}
	});

	it('are the point lens far from the hole', () => {
		const r = 1e8;
		const ring = Math.sqrt(2 / r);
		for (const beta of [0.01 * ring, ring, 3 * ring]) {
			const exact = starImages(r, beta);
			const point = pointLens(beta, ring);
			expect(exact.theta[0] / point.theta[0]).toBeCloseTo(1, 3);
			expect(exact.theta[1] / -point.theta[1]).toBeCloseTo(1, 3);
			expect(exact.magnification[0] / point.magnification[0]).toBeCloseTo(1, 3);
			expect(exact.magnification[1] / point.magnification[1]).toBeCloseTo(1, 3);
		}
	});

	it('keep the source in place at the far pole, fainter by the squeeze of the sky', () => {
		const { theta, magnification } = starImages(1.01, Math.PI);
		expect(theta[0]).toBe(Math.PI);
		// The whole sky is in a disc about the pole.
		expect(magnification[0]).toBeGreaterThan(0);
		expect(magnification[0]).toBeLessThan(0.1);
	});
});

describe('the image table', () => {
	it('holds finite values', () => {
		expect(imageTable().every(Number.isFinite)).toBe(true);
	});

	it('gives the primary image to 2e-4 rad and 1e-4 of its flux', () => {
		for (const r of RADII) {
			for (const beta of sources(r, 40)) {
				const exact = starImages(r, beta);
				const got = tableImages(1 / r, beta, FAR);
				expect(Math.abs(got.theta[0] - exact.theta[0])).toBeLessThan(2e-4);
				expect(Math.abs(got.magnification[0] / exact.magnification[0] - 1)).toBeLessThan(1e-4);
			}
		}
	});

	it('gives the secondary image within six Einstein angles to 1e-3 rad and 0.5% of its flux', () => {
		for (const r of RADII) {
			for (const beta of sources(r, 40)) {
				if (beta > 6 * Math.sqrt(2 / r)) continue;
				const exact = starImages(r, beta);
				const got = tableImages(1 / r, beta, FAR);
				expect(Math.abs(got.theta[1] - exact.theta[1])).toBeLessThan(1e-3);
				expect(Math.abs(got.magnification[1] / exact.magnification[1] - 1)).toBeLessThan(5e-3);
			}
		}
	});

	it('is not needed where the lens leaves it out: the point lens holds to 0.1 mrad', () => {
		// At 1 mrad a pixel the table starts to count near 1e4 Schwarzschild radii.
		for (const r of [1e4, 1e5, 1e6]) {
			for (const beta of sources(r, 40)) {
				const exact = starImages(r, beta);
				const got = tableImages(1 / r, beta, { table: 0, reach: 1, soft: 0 });
				expect(Math.abs(got.theta[0] - exact.theta[0])).toBeLessThan(1.5e-4);
			}
		}
	});

	it('bounds the flux of a source on the axis by its drawn radius', () => {
		const soft = 1e-3;
		const ring = Math.sqrt(2 / 1e4);
		const got = tableImages(1e-4, 0, { table: 1, reach: 1, soft });
		expect(got.magnification[0]).toBeGreaterThan(0.4 * (ring / soft));
		expect(got.magnification[0]).toBeLessThan(0.6 * (ring / soft));
		expect(got.magnification[1]).toBeLessThan(0.6 * (ring / soft));
	});

	it('leaves a source in front of the hole where it is', () => {
		const got = tableImages(0.2, 0.3, { table: 1, reach: 0, soft: 1e-3 });
		expect(got.theta[0]).toBe(0.3);
		expect(got.magnification[0]).toBeCloseTo(1, 4);
		expect(got.magnification[1]).toBe(0);
	});

	it('keeps the flux of a source in front of the hole on the axis and next to it', () => {
		const soft = 1.25e-3;
		for (const u of [1e-7, 1e-3, 0.2, 0.9]) {
			for (const beta of [0, 1e-9, 0.4 * soft, soft]) {
				const got = tableImages(u, beta, { table: 1, reach: 0, soft });
				expect(got.theta[0]).toBe(beta);
				expect(got.magnification[0]).toBeCloseTo(1, 12);
				expect(got.magnification[1]).toBe(0);
			}
		}
	});

	it('does not dim a source near the axis of a ring smaller than its dot', () => {
		const soft = 1.25e-3;
		// Einstein angles of 0.36 and 0.04 of the dot's radius.
		for (const u of [1e-7, 1e-9]) {
			const ring = Math.sqrt(2 * u);
			for (const table of [0, 1]) {
				for (const beta of [0, 0.1 * ring, ring, 0.4 * soft, soft, 3 * soft]) {
					const wide = Math.hypot(beta, soft);
					const point = pointLens(wide, ring);
					const got = tableImages(u, beta, { table, reach: 1, soft });
					expect(got.magnification[0]).toBeGreaterThan(0.999);
					expect(got.magnification[0] / point.magnification[0]).toBeCloseTo(1, 3);
					expect(got.magnification[1]).toBeLessThan((ring / soft) ** 4);
				}
			}
		}
	});

	it('has the flux of a source its drawn radius farther from the axis', () => {
		const soft = 2e-3;
		for (const r of [1.5, 10, 1000, 1e5]) {
			for (const beta of [0, 0.3 * soft, soft, 3 * soft]) {
				const wide = Math.hypot(beta, soft);
				const exact = starImages(r, wide).magnification;
				const got = tableImages(1 / r, beta, { table: 1, reach: 1, soft });
				expect(got.magnification[0] / exact[0]).toBeCloseTo(1, 2);
				const second = (exact[1] * Math.sin(wide)) / Math.hypot(Math.sin(beta), soft);
				expect(got.magnification[1] / second).toBeCloseTo(1, 2);
			}
		}
	});
});
