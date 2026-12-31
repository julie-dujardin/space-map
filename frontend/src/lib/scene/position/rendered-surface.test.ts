import { describe, it, expect, vi } from 'vitest';
import type { BodyObjects } from '#lib/scene/types.ts';
import {
	groundPointKm,
	groundRadialKm,
	loadRadii,
	renderedSeatAt,
	renderedSurfaceRadialKm,
	triangleNormalKm,
	trianglePointKm
} from './rendered-surface';

vi.mock('#lib/fetch/objects/object-data.ts', () => ({
	fetchObjectDetail: async () => ({ global: { radii: { a: 6378, b: 6378, c: 6357 } } })
}));

/** Flat quad in the z=0 plane at radius ~1000 on +y, corners TL/TR/BL/BR. */
const flat: [number, number, number][] = [
	[-1, 1000, -1],
	[1, 1000, -1],
	[-1, 1000, 1],
	[1, 1000, 1]
];

/** Same quad with BL lifted — the two facets now have distinct normals. */
const bent: [number, number, number][] = [
	[-1, 1000, -1],
	[1, 1000, -1],
	[-1, 1002, 1],
	[1, 1000, 1]
];

describe('triangleNormalKm', () => {
	it('points outward (away from the body centre) on a flat facet', () => {
		const n = triangleNormalKm(flat, 0.5, 0.5);
		expect(n[0]).toBeCloseTo(0, 12);
		expect(n[1]).toBeCloseTo(1, 12);
		expect(n[2]).toBeCloseTo(0, 12);
	});

	it('matches the facet trianglePointKm seats on across the diagonal', () => {
		// tx > ty → TL-TR-BR triangle, untouched by the BL lift.
		const nUpper = triangleNormalKm(bent, 0.8, 0.2);
		expect(nUpper[1]).toBeCloseTo(1, 12);
		// tx < ty → TL-BL-BR triangle, tilted by the lifted BL corner.
		const nLower = triangleNormalKm(bent, 0.2, 0.8);
		expect(nLower[1]).toBeLessThan(1);
		expect(Math.hypot(...nLower)).toBeCloseTo(1, 12);
		// The seat and the normal must agree on the facet: a point of the lower
		// triangle lies on the plane through TL with normal nLower.
		const seat = trianglePointKm(bent, 0.2, 0.8);
		const d =
			(seat[0] - bent[0][0]) * nLower[0] +
			(seat[1] - bent[0][1]) * nLower[1] +
			(seat[2] - bent[0][2]) * nLower[2];
		expect(d).toBeCloseTo(0, 10);
	});
});

describe('groundPointKm', () => {
	it('stands on the ellipsoid over the coarse mesh of a far body', async () => {
		const far = { currentSegments: 24 } as unknown as BodyObjects;
		const lat = (28.5 * Math.PI) / 180;
		const lon = (-80.6 * Math.PI) / 180;
		const ground = () => groundPointKm(far, 'naif-399', 6371, lat, lon);
		await vi.waitFor(() => expect(ground()).not.toBeNull());
		const [x, y, z] = ground()!;
		expect(Math.hypot(x / 6378, y / 6357, z / 6378)).toBeCloseTo(1, 12);
		const up = Math.hypot(x, y, z);
		const facet = renderedSurfaceRadialKm(far, 'naif-399', 6371, [x / up, y / up, z / up])!;
		expect(facet).toBeLessThan(up - 20);
		// A landed probe too.
		expect(renderedSeatAt(far, 'naif-399', 6371, lat, lon)!.pointKm).toEqual([x, y, z]);
	});

	it('stands on the ground between far-off vertices of a terrain window', async () => {
		const deg = Math.PI / 180;
		const window = {
			terrainWindow: {
				thetas: Float64Array.of(60 * deg, 70 * deg),
				phis: Float64Array.of(100 * deg, 110 * deg),
				riseKm: Float32Array.of(1, 1, 3, 3)
			}
		} as unknown as BodyObjects;
		const at = [25 * deg, (105 + 180) * deg] as const;
		await loadRadii('naif-399');
		const [x, y, z] = groundPointKm(window, 'naif-399', 6371, ...at)!;
		expect(Math.hypot(x / 6378, y / 6357, z / 6378)).toBeCloseTo(1 + 2 / 6371, 9);
		const [a, b, c] = groundPointKm({} as BodyObjects, 'naif-399', 6371, ...at)!;
		const range = Math.hypot(x, y, z);
		const dir: [number, number, number] = [x / range, y / range, z / range];
		expect((x * a + y * b + z * c) / range / Math.hypot(a, b, c)).toBeCloseTo(1, 12);
		expect(groundRadialKm(window, 'naif-399', 6371, dir)).toBeCloseTo(range, 6);
	});

	it('takes heights that are whole radii as the shape itself', () => {
		const vesta = {
			currentSegments: 24,
			displacementMap: { image: { data: Float32Array.of(0.5, 0.5), width: 2, height: 1 } },
			displacementMeta: { bias_km: 210, scale_km: 40, absolute_radius: true }
		} as unknown as BodyObjects;
		const pole = groundPointKm(vesta, 'spkid-20000004', 289, -Math.PI / 2, 0)!;
		expect(Math.hypot(...pole)).toBeCloseTo(230, 9);
	});
});
