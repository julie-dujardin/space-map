import { Matrix3, Texture, Vector4 } from 'three';
import { describe, expect, it } from 'vitest';
import { blurTaps, lensedGlow, viewShare } from './lensed';

/** A bilinear read of `row` at `x` texels from the centre of texel 0. */
function bilinear(row: readonly number[], x: number): number {
	const i = Math.floor(x);
	const t = x - i;
	return row[i] * (1 - t) + row[i + 1] * t;
}

const uniforms = () => ({
	uMap: { value: null },
	uExposure: { value: 2 },
	uShare: { value: 1 },
	uCurve: { value: 0 },
	uLift: { value: 1 },
	uSoften: { value: 3 },
	uLens: { value: new Vector4(1, 1, 0, 0) },
	uRayAxes: { value: new Matrix3() }
});

describe('the blur in two reads', () => {
	it('is the composite’s three reads of a Gaussian of one texel, at any place in a texel', () => {
		const row = [0.3, 1.7, 0.2, 4.1, 0.9, 2.2, 0.05, 1.1];
		const side = Math.exp(-0.5);
		for (const frac of [0, 0.01, 0.25, 0.5, 0.731, 0.999]) {
			const x = 3 + frac;
			const three =
				(side * bilinear(row, x - 1) + bilinear(row, x) + side * bilinear(row, x + 1)) /
				(1 + 2 * side);
			const { offset, weight } = blurTaps(frac);
			const two =
				weight[0] * bilinear(row, 3 + offset[0]) + weight[1] * bilinear(row, 3 + offset[1]);
			expect(two).toBeCloseTo(three, 12);
			expect(weight[0] + weight[1]).toBeCloseTo(1, 12);
			// Each read stays between its own two texels.
			expect(offset[0]).toBeGreaterThanOrEqual(-1);
			expect(offset[0]).toBeLessThanOrEqual(0);
			expect(offset[1]).toBeGreaterThanOrEqual(1);
			expect(offset[1]).toBeLessThanOrEqual(2);
		}
	});
});

describe('the share of the screen target', () => {
	it('is all of a direction in view, to the very edge', () => {
		expect(viewShare(0, 0, true)).toBe(1);
		expect(viewShare(-1, 1, true)).toBe(1);
		expect(viewShare(0.3, -0.99, true)).toBe(1);
	});

	it('falls to none over a thin band past the edge, by the farther axis', () => {
		expect(viewShare(1.015, 0, true)).toBeCloseTo(0.5, 12);
		expect(viewShare(0.5, -1.015, true)).toBeCloseTo(0.5, 12);
		expect(viewShare(1.03, 0, true)).toBe(0);
		expect(viewShare(1.01, 5, true)).toBe(0);
		expect(viewShare(1.02, 0, true)).toBeLessThan(viewShare(1.01, 0, true));
	});

	it('is none behind the camera, whatever the place', () => {
		expect(viewShare(0, 0, false)).toBe(0);
	});
});

describe('the lensed glow', () => {
	it('reads the composite’s own uniform objects, so it follows what the composite shows', () => {
		const from = uniforms();
		const sky = lensedGlow(from);
		for (const name of ['uMap', 'uExposure', 'uShare', 'uCurve', 'uLift', 'uSoften', 'uLens']) {
			expect(sky.uniforms[name]).toBe(from[name as keyof typeof from]);
		}
		expect(sky.uniforms.uRayAxes).toBeUndefined();
	});

	it('draws after the glow’s composites and before the far regions', () => {
		const { renderOrder } = lensedGlow(uniforms());
		expect(renderOrder).toBeGreaterThan(-1e6);
		expect(renderOrder).toBeLessThan(-1e6 + 1);
	});

	it('reads an all-sky map only where the renderer keeps one', () => {
		const map = { value: null };
		const axes = new Matrix3();
		const with_ = lensedGlow(uniforms(), { map, size: 512, axes });
		expect(with_.uniforms.uGlowAround).toBe(map);
		expect(with_.uniforms.uGlowAxes.value).toBe(axes);
		expect(with_.glsl).toContain('uGlowAround');
		const without = lensedGlow(uniforms());
		expect(without.uniforms.uGlowAround).toBeUndefined();
		expect(without.glsl).not.toContain('uGlowAround');
	});

	it('reads the map only while the renderer holds it: the view’s edge stands in till then', () => {
		const map = { value: null as Texture | null };
		const sky = lensedGlow(uniforms(), { map, size: 512, axes: new Matrix3() });
		sky.update!();
		expect(sky.uniforms.uGlowHeld.value).toBe(0);
		map.value = new Texture();
		sky.update!();
		expect(sky.uniforms.uGlowHeld.value).toBe(1);
		map.value = null;
		sky.update!();
		expect(sky.uniforms.uGlowHeld.value).toBe(0);
		// One program for both, and the edge is the read of a glow with no map.
		expect(sky.glsl).toContain('if (uGlowHeld > 0.5)');
		expect(sky.glsl).toContain('light = bhGlowEdge(q);');
		expect(lensedGlow(uniforms()).glsl).toContain('light = bhGlowEdge(q);');
	});

	it('takes a byte target’s light out of its log after the blur', () => {
		expect(lensedGlow(uniforms()).glsl).not.toContain('exp2');
		expect(lensedGlow(uniforms(), null, { floor: 0.01, span: 22 }).glsl).toContain(
			'exp2(sum * 22.0)'
		);
	});
});
