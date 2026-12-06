import { describe, expect, it } from 'vitest';
import {
	CLUSTER_GONE_RAD,
	CLUSTER_WHOLE_RAD,
	clusterPointShare,
	starDot,
	starVertexShader
} from './material';

describe("a star cluster's point", () => {
	it('is gone where its members are resolved: the Pleiades from the Sun', () => {
		for (const r50 of [2, 3, 4]) expect(clusterPointShare(r50, 136)).toBe(0);
	});

	it('is whole where the cluster is small on the sky: a globular at 5 kpc', () => {
		expect(clusterPointShare(3, 5_000)).toBe(1);
	});

	it('fades as the camera comes near: an LMC cluster from its focus', () => {
		const r50 = 3;
		const shares = [50_000, 2_000, 1_000, 500, 300, 0.005].map((d) => clusterPointShare(r50, d));
		expect(shares.slice(0, 2)).toEqual([1, 1]);
		expect(shares[2]).toBeLessThan(1);
		expect(shares[3]).toBeLessThan(shares[2]);
		expect(shares[3]).toBeGreaterThan(0);
		expect(shares.slice(4)).toEqual([0, 0]);
	});

	it('is whole up to a tenth of a degree and gone from half a degree, smooth between', () => {
		expect(clusterPointShare(CLUSTER_WHOLE_RAD, 1)).toBe(1);
		expect(clusterPointShare(CLUSTER_GONE_RAD, 1)).toBe(0);
		expect(clusterPointShare((CLUSTER_WHOLE_RAD + CLUSTER_GONE_RAD) / 2, 1)).toBeCloseTo(0.5, 12);
		let last = 1;
		for (let k = 0; k <= 100; k++) {
			const theta = CLUSTER_WHOLE_RAD + ((CLUSTER_GONE_RAD - CLUSTER_WHOLE_RAD) * k) / 100;
			const share = clusterPointShare(theta, 1);
			expect(share).toBeLessThanOrEqual(last);
			expect(last - share).toBeLessThan(0.016);
			last = share;
		}
		expect(clusterPointShare(5, 0)).toBe(0);
	});

	it('has the same bounds in the vertex shader', () => {
		const shader = starVertexShader();
		expect(shader).toContain(
			`smoothstep(${CLUSTER_WHOLE_RAD.toExponential(6)}, ${CLUSTER_GONE_RAD.toExponential(6)}, fadeSize / max(pc, 1e-9))`
		);
	});
});

describe("a star's dot", () => {
	const light = (above: number) => starDot(above).light;

	it('is none at the limit and fades in over the first magnitude', () => {
		expect(light(0)).toBe(0);
		expect(light(-2)).toBe(0);
		expect(light(0.5)).toBeGreaterThan(0);
		expect(light(0.5)).toBeLessThan(light(1));
	});

	it('fills the core between 4 and 5 magnitudes over the limit', () => {
		expect(light(4)).toBeLessThan(1);
		expect(light(5)).toBe(1);
		expect(light(12)).toBe(1);
	});

	it('keeps its size until the core is full, then grows with the light', () => {
		expect(starDot(1).sizePx).toBe(starDot(4).sizePx);
		expect(starDot(8).sizePx).toBeGreaterThan(starDot(5).sizePx);
		expect(starDot(40).sizePx).toBe(starDot(60).sizePx);
	});
});
