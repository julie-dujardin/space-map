import { describe, expect, it } from 'vitest';
import { BufferAttribute, BufferGeometry } from 'three';
import {
	BULGE_N,
	BULGE_VARIANCES,
	BULGE_WEIGHTS,
	DISC_VARIANCES,
	DISC_WEIGHTS,
	GALAXY_SPRITE_SHADERS,
	SPRITE_REACH,
	bulgeWeights,
	handoverLight,
	makeGalaxySprites,
	noRows,
	showSprites,
	spriteComponents,
	spriteLight
} from './galaxy-sprite';
import { SPRITE_FROM_PX, SPRITE_FULL_PX, type ShapeRows } from './galaxy-shape';
import { NO_FLOOR, starUniforms } from './material';
import { GALAXY_CARD_SHADERS } from './galaxy-card';
import { setReversedDepth } from '#lib/scene/setup/depth-mode.ts';

/** The light of a sprite summed over a grid of device pixels. */
function summed(
	m: [number, number, number],
	blur: number,
	weights: readonly number[],
	variances: readonly number[],
	half: number
): number {
	const components = spriteComponents(m, blur, weights, variances);
	let total = 0;
	for (let y = -half; y <= half; y += 0.25) {
		for (let x = -half; x <= half; x += 0.25) {
			total += spriteLight(m, blur, variances, components, x, y) * 0.0625;
		}
	}
	return total;
}

describe('the profiles of a sprite', () => {
	it('hold all the light: weights sum to 1', () => {
		const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);
		expect(sum(DISC_WEIGHTS)).toBeCloseTo(1, 5);
		for (const weights of BULGE_WEIGHTS) expect(sum(weights)).toBeCloseTo(1, 5);
		expect(BULGE_WEIGHTS).toHaveLength(BULGE_N.length);
	});

	it('give a small n less light far out than n = 4', () => {
		// The share of the bulge's light in its two widest Gaussians.
		const wings = (weights: number[]) => weights[4] + weights[5];
		expect(wings(bulgeWeights(0.71))).toBeLessThan(wings(bulgeWeights(4)) / 2);
	});

	it('take the weights of an n between two in log n, held at the ends', () => {
		BULGE_N.forEach((n, k) => {
			bulgeWeights(n).forEach((w, j) => expect(w).toBeCloseTo(BULGE_WEIGHTS[k][j], 9));
		});
		const between = bulgeWeights(Math.sqrt(BULGE_N[2] * BULGE_N[3]));
		between.forEach((w, j) =>
			expect(w).toBeCloseTo((BULGE_WEIGHTS[2][j] + BULGE_WEIGHTS[3][j]) / 2, 9)
		);
		expect(bulgeWeights(0.1)).toEqual(BULGE_WEIGHTS[0]);
		expect(bulgeWeights(40)).toEqual(BULGE_WEIGHTS[BULGE_N.length - 1]);
		expect(BULGE_N[0]).toBe(0.5);
		expect(BULGE_N[BULGE_N.length - 1]).toBe(8);
	});

	it('spread the light over the pixels whatever the tilt and the blur', () => {
		// A disc of r_e 4 px tilted 70° on an axis at 30°, a bulge of 1.5 px.
		const c = Math.cos(Math.PI / 6);
		const s = Math.sin(Math.PI / 6);
		const major = 16;
		const minor = 16 * 0.36 ** 2;
		const m: [number, number, number] = [
			c * c * major + s * s * minor,
			c * s * (major - minor),
			s * s * major + c * c * minor
		];
		expect(summed(m, 0.16, DISC_WEIGHTS, DISC_VARIANCES, 40)).toBeCloseTo(1, 3);
		const bulge: [number, number, number] = [2.25, 0, 2.25 * 0.63 ** 2];
		// The widest Gaussian of an n = 4 bulge reaches far: 4.4 r_e for its σ.
		for (const weights of BULGE_WEIGHTS) {
			expect(summed(bulge, 0.16, weights, BULGE_VARIANCES, 60)).toBeCloseTo(1, 2);
		}
		// An edge-on disc, thinner than a pixel: the blur holds it.
		const edge: [number, number, number] = [16, 0, 1e-6];
		expect(summed(edge, 0.16, DISC_WEIGHTS, DISC_VARIANCES, 40)).toBeCloseTo(1, 3);
	});

	it('has the point dot look when the galaxy is under a pixel', () => {
		const components = spriteComponents([1e-4, 0, 1e-4], 0.16, DISC_WEIGHTS, DISC_VARIANCES);
		const centre = spriteLight([1e-4, 0, 1e-4], 0.16, DISC_VARIANCES, components, 0, 0);
		const off = spriteLight([1e-4, 0, 1e-4], 0.16, DISC_VARIANCES, components, 0.4, 0);
		// exp(−r² / 2σ²) of the dot's own Gaussian.
		expect(off / centre).toBeCloseTo(Math.exp(-0.16 / 0.32), 3);
	});
});

describe('the light of a galaxy as the camera comes near', () => {
	/** A galaxy of absolute V `mag` and half-light radius `radiusPc`, from
	 *  `distancePc`, with the limit at `limit` and 1080 px over 60°. */
	function light(mag: number, radiusPc: number, distancePc: number, limit = 14) {
		const above = limit - (mag + 5 * Math.log10(distancePc / 10));
		const px = ((2 * radiusPc) / distancePc) * (1080 / (Math.PI / 3));
		const { point, sprite } = handoverLight(above, px, 2);
		return { px, total: point + sprite, point, sprite };
	}

	it('keeps the total light across the handover, step by step', () => {
		// An M 31 seen from 5 to 40 Mpc: its half-light diameter goes through 1 and 2 px.
		let last: number | null = null;
		let crossed = 0;
		for (let d = 40e6; d > 5e6; d *= 0.995) {
			const { px, total } = light(-21, 6000, d);
			if (px > 1 && px < SPRITE_FULL_PX) crossed++;
			if (last !== null) {
				// Each step brings the camera 0.5% nearer: the flux rises 1%.
				expect(total / last).toBeGreaterThan(1);
				expect(total / last).toBeLessThan(1.012);
			}
			last = total;
		}
		expect(crossed).toBeGreaterThan(10);
	});

	it('draws the point alone under 1 px and the sprite alone past 2 px', () => {
		const far = light(-21, 6000, 40e6);
		expect(far.px).toBeLessThan(1);
		expect(far.sprite).toBe(0);
		const near = light(-21, 6000, 4e6);
		expect(near.px).toBeGreaterThan(SPRITE_FULL_PX);
		expect(near.point).toBe(0);
	});

	it('goes as the flux past the handover, with the surface brightness kept', () => {
		const a = light(-21, 6000, 4e6);
		const b = light(-21, 6000, 2e6);
		expect(b.total / a.total).toBeCloseTo(4, 6);
	});

	it('goes as the flux far past the size cap of the dot', () => {
		// From 1 Mpc M 31 is 10 magnitudes over the limit: its dot stopped growing at 7.5.
		let last = light(-21, 6000, 1e6).total;
		for (const d of [5e5, 2.5e5, 1.25e5]) {
			const { total } = light(-21, 6000, d);
			expect(total / last).toBeCloseTo(4, 6);
			last = total;
		}
	});
});

describe("a node's sprites", () => {
	const radii = [100, 5000, 0, 2000];
	const n = radii.length;
	const node = new BufferGeometry();
	node.setAttribute('position', new BufferAttribute(new Float32Array(3 * n), 3));
	node.setAttribute('mag', new BufferAttribute(new Float32Array(n), 1));
	node.setAttribute('starColour', new BufferAttribute(new Uint8Array(3 * n), 3, true));
	node.setAttribute('restColour', new BufferAttribute(new Float32Array(n), 1));
	const shapes: ShapeRows = {
		rows: n,
		radiusPc: Float32Array.from(radii),
		tilt: new Int16Array(4 * n),
		thickness: new Float32Array(n),
		bulge: new Float32Array(n),
		bulgeIndex: Float32Array.from([1, 1, 1, 1]),
		bulgeRatio: Float32Array.from([0.2, 0.2, 0, 0.2]),
		type: new Uint8Array(n),
		shaped: 3,
		imaged: [],
		bytes: 0
	};
	const own = {
		uFade: { value: 1 },
		uShapeShare: { value: 1 },
		uFloor: { value: NO_FLOOR },
		...noRows()
	};
	const sprites = makeGalaxySprites(node, shapes, [0, 0, 0], starUniforms(true), own)!;

	it('hold the galaxies with a shape, largest first, with their rows', () => {
		expect([...sprites.radiusPc]).toEqual([5000, 2000, 100]);
		expect([...(sprites.mesh.geometry.getAttribute('row').array as Float32Array)]).toEqual([
			1, 3, 0
		]);
		expect(sprites.reachPc).toBe(5000 * SPRITE_REACH);
	});

	it('reach farther for a bulge wider than its galaxy', () => {
		// A bulge three times the galaxy's half-light radius: Re / h 3 × 1.6783.
		const wide = { ...shapes, bulgeRatio: Float32Array.from([0.2, 0.2, 0, 5.0349]) };
		const found = makeGalaxySprites(node, wide, [0, 0, 0], starUniforms(true), own)!;
		expect(found.reachPc / (2000 * SPRITE_REACH * 3)).toBeCloseTo(1, 4);
	});

	it('hold the rows asked for alone, with a shape', () => {
		const one = makeGalaxySprites(node, shapes, [0, 0, 0], starUniforms(true), own, [3])!;
		expect([...(one.mesh.geometry.getAttribute('row').array as Float32Array)]).toEqual([3]);
		expect(makeGalaxySprites(node, shapes, [0, 0, 0], starUniforms(true), own, [2])).toBeNull();
	});

	it('draw only the galaxies that can span SPRITE_FROM_PX', () => {
		const pixel = 1e-3;
		// From 3 Mpc a 2,000 pc radius spans 1.33 px, a 100 pc one 0.07.
		showSprites(sprites, 3e6, pixel);
		expect(sprites.mesh.geometry.instanceCount).toBe(2);
		showSprites(sprites, (2 * 5000) / (SPRITE_FROM_PX * pixel), pixel);
		expect(sprites.mesh.geometry.instanceCount).toBe(1);
		showSprites(sprites, 1e9, pixel);
		expect(sprites.mesh.geometry.instanceCount).toBe(0);
		showSprites(sprites, 0, pixel);
		expect(sprites.mesh.geometry.instanceCount).toBe(3);
	});
});

describe('the sprite shaders', () => {
	it('sum the same components as the CPU', () => {
		for (const v of [...DISC_VARIANCES, ...BULGE_VARIANCES]) {
			expect(GALAXY_SPRITE_SHADERS.fragment).toContain(v.toExponential(6));
		}
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('galaxySpriteGrowth(px)');
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('galaxySpriteShare(px)');
		// The light before the dot's caps; no sprite for a hidden or shared row.
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('starEnergy(above)');
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('at == uShareRow');
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('uHidden[0]');
		// The row's own n and size; one varying for each bulge Gaussian, whatever the n.
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('attribute vec2 bulgeShape');
		const varyings = GALAXY_SPRITE_SHADERS.vertex.match(/vBulge\d+ = /g);
		expect(varyings).toHaveLength(BULGE_VARIANCES.length);
	});

	it('hold a sprite past the far plane on it in the depth mode set after load', () => {
		setReversedDepth(true);
		try {
			expect(GALAXY_SPRITE_SHADERS.vertex).toContain('max(gl_Position.z, 0.0)');
			expect(GALAXY_CARD_SHADERS.vertex).toContain('max(gl_Position.z, 0.0)');
		} finally {
			setReversedDepth(false);
		}
	});
});
