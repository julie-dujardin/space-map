import { describe, expect, it } from 'vitest';
import { BLOOM_THRESHOLD } from '#lib/scene/lighting.ts';
import {
	CLOUD_LIGHT_GLSL,
	ambientSource,
	cloudPhase,
	diffuseFalloff,
	diffuseGain,
	diffuseSource,
	faceCosine,
	groundThrough,
	groundTransmit,
	heldLuma,
	sunDepths
} from './cloud-light';
import { runGlsl } from './test-helpers';

/**
 * Radiance out of the top of a flat layer of optical depth `tau`, seen at
 * cosine `muView` to the vertical, with the Sun at sine `mu0` over the horizon
 * and a unit irradiance, as far in a deck as `deck`: the march's sources,
 * integrated down the view.
 * The phase takes the Sun behind the camera's vertical plane, as for the gain.
 */
function slabRadiance(tau: number, mu0: number, muView = 1, steps = 4000, deck = 0): number {
	let sum = 0;
	for (let i = 0; i < steps; i++) {
		const t = ((i + 0.5) / steps) * tau;
		const tauSun = t / mu0;
		const source =
			cloudPhase(-mu0 * muView) * Math.exp(-tauSun) +
			diffuseSource(tauSun, faceCosine(tauSun, t, mu0), tau, muView, deck);
		sum += (source * Math.exp(-t / muView) * (tau / steps)) / muView;
	}
	return sum;
}

describe('heldLuma', () => {
	it('keeps the brightest cloud under the bloom, and its order', () => {
		expect(heldLuma(0.5)).toBe(0.5);
		expect(heldLuma(50)).toBeLessThan(BLOOM_THRESHOLD);
		for (let luma = 0.5; luma < 1.5; luma += 0.05)
			expect(heldLuma(luma + 0.05)).toBeGreaterThan(heldLuma(luma));
	});
});

describe('cloud light', () => {
	it('lights a flat layer under an overhead Sun as the flat shell lights it, seen from any height', () => {
		for (const tau of [0.05, 0.5, 2, 8, 40]) {
			for (const muView of [1, 0.7, 0.4, 0.15]) {
				for (const deck of [0, 0.5, 1]) {
					expect(slabRadiance(tau, 1, muView, 20000, deck)).toBeCloseTo(
						-Math.expm1(-tau) / Math.PI,
						3
					);
				}
			}
		}
	});

	it('dims a thick layer with the height of the Sun, as a Lambert surface', () => {
		const noon = slabRadiance(40, 1);
		for (const mu0 of [0.7, 0.4, 0.2]) {
			const ratio = slabRadiance(40, mu0) / noon;
			expect(ratio).toBeGreaterThan(0.85 * mu0);
			expect(ratio).toBeLessThan(1.25 * mu0);
		}
	});

	it('takes the face as the Sun’s height in a flat layer, and as 1 on a side facing it', () => {
		for (const mu0 of [1, 0.5, 0.1]) expect(faceCosine(3 / mu0, 3, mu0)).toBeCloseTo(mu0, 9);
		expect(faceCosine(0.2, 5, 0.1)).toBe(1);
	});

	it('sends 1/π of the sky’s light from a thick layer, seen from any height', () => {
		for (const muView of [1, 0.5, 0.2]) {
			let sum = 0;
			for (let i = 0; i < 40000; i++) {
				const t = (i + 0.5) / 400;
				sum += (ambientSource(t, muView) * Math.exp(-t / muView)) / 400 / muView;
			}
			expect(sum).toBeCloseTo(1 / Math.PI, 4);
		}
	});

	it('keeps a ray along a lit face within two fifths of a white Lambert face', () => {
		for (const muView of [1, 0.7, 0.4, 0.15]) {
			for (const depth of [0, 0.5, 1, 2]) {
				const source =
					cloudPhase(-muView) * Math.exp(-depth) + diffuseSource(depth, 1, 40, muView, 0);
				expect(source).toBeLessThan(1.4 / Math.PI);
			}
			expect(ambientSource(0, muView)).toBeLessThan(1.2 / Math.PI);
		}
	});

	it('lights the side of an element apart that faces the Sun, but not through it', () => {
		for (const mu0 of [0.8, 0.4, 0.1]) {
			const [single, diffuse] = sunDepths(0.3, 2, mu0, 0);
			expect(single).toBeCloseTo(2 / mu0, 9);
			expect(diffuse).toBeCloseTo(0.3, 9);
			expect(faceCosine(diffuse, 2, mu0)).toBe(1);
		}
	});

	it('leaves the depths of a flat layer as they are', () => {
		for (const mu0 of [1, 0.6, 0.2])
			for (const deck of [0, 0.5, 1])
				for (const depth of sunDepths(2 / mu0, 2, mu0, deck)) expect(depth).toBeCloseTo(2 / mu0, 9);
	});

	it('shades the far side of an element apart more than a flat top', () => {
		for (const mu0 of [1, 0.5, 0.1])
			for (const depth of sunDepths(25, 0.5, mu0, 0)) expect(depth).toBeGreaterThan(25);
	});

	it('leaves the base of a thick column under a fifth of the light of its top', () => {
		const lit = (depth: number) => diffuseSource(depth, 1, 3.5, 1, 0);
		expect(lit(3.5)).toBeLessThan(0.2 * lit(0));
	});

	it('lights the shadow side of a lump in a dense deck as a flat top, and keeps its own Sun', () => {
		const [single, diffuse] = sunDepths(6, 0.5, 0.5, 1);
		expect(single).toBe(6);
		expect(diffuse).toBe(1);
		for (const depth of sunDepths(0.2, 0.5, 0.5, 1)) expect(depth).toBeCloseTo(0.2, 12);
	});

	it('lets the ground’s light through a column’s top only as the column lets light through', () => {
		expect(groundThrough(3, 1)).toBe(1);
		expect(groundThrough(3, -1)).toBeCloseTo(Math.exp(-3), 12);
		expect(groundThrough(0, -1)).toBe(1);
		expect(groundThrough(3, 0)).toBeGreaterThan(groundThrough(3, -0.1));
	});

	it('never takes light away, for thin cloud seen near the horizon', () => {
		for (const tau of [1e-4, 1e-3, 0.01, 0.1, 1])
			for (const muView of [0.05, 0.1, 0.3])
				for (const skin of [0, 1.5])
					expect(diffuseGain(tau, muView, skin)).toBeGreaterThanOrEqual(0);
	});

	it('lets less light through to the ground as the layer thickens', () => {
		// Under a lower Sun thin cloud can be a little darker than thicker cloud:
		// the light scattered once is in neither part.
		for (const mu0 of [1, 0.6, 0.3]) {
			let last = groundTransmit(1, 0);
			expect(last).toBe(1);
			for (const tau of [0.02, 0.1, 0.5, 1, 2, 4, 10]) {
				const through = groundTransmit(Math.exp(-tau / mu0), tau);
				expect(through).toBeLessThan(last);
				last = through;
			}
		}
	});

	it('lights the ground with the diffuse light that the base of a deck sends', () => {
		for (const tau of [0.3, 1, 2, 3.5]) {
			for (const mu0 of [1, 0.4]) {
				let flux = 0;
				for (let m = 0; m < 40; m++) {
					const mu = (m + 0.5) / 40;
					for (let i = 0; i < 1000; i++) {
						const t = ((i + 0.5) / 1000) * tau;
						const source = diffuseSource(t / mu0, faceCosine(t / mu0, t, mu0), tau, mu, 1);
						flux += (2 * Math.PI * source * Math.exp(-(tau - t) / mu) * tau) / 40000;
					}
				}
				expect(Math.abs(groundTransmit(0, tau) / (flux / mu0) - 1)).toBeLessThan(0.1);
			}
		}
	});

	it('peaks forward', () => {
		expect(cloudPhase(1)).toBeGreaterThan(10 * cloudPhase(0));
		expect(cloudPhase(-1)).toBeGreaterThan(cloudPhase(0));
	});

	it('has GLSL twins that agree', () => {
		const glsl = runGlsl(CLOUD_LIGHT_GLSL);
		for (const luma of [0, 0.5, 0.7, 0.9, 1.5, 10])
			expect(glsl.heldLuma(luma)).toBeCloseTo(heldLuma(luma), 9);
		for (const mu of [-1, -0.3, 0, 0.5, 0.99, 1])
			expect(glsl.cloudPhase(mu)).toBeCloseTo(cloudPhase(mu), 9);
		for (const tau of [0, 1e-3, 0.3, 2, 30, 200]) {
			for (const skin of [0, 1.5]) {
				for (const muView of [1, 0.3, 0.01])
					expect(glsl.diffuseGain(tau, muView, skin)).toBeCloseTo(
						diffuseGain(tau, muView, skin),
						5
					);
				expect(glsl.diffuseFalloff(tau, skin)).toBeCloseTo(diffuseFalloff(tau, skin), 9);
			}
			expect(glsl.ambientSource(tau, 0.4)).toBeCloseTo(ambientSource(tau, 0.4), 9);
			expect(glsl.groundTransmit(0.2, tau)).toBeCloseTo(groundTransmit(0.2, tau), 5);
			for (const above of [0, 0.5 * tau]) {
				for (const mu0 of [-0.1, 0.2, 1]) {
					expect(glsl.faceCosine(tau, above, mu0)).toBeCloseTo(faceCosine(tau, above, mu0), 9);
				}
			}
			for (const deck of [0, 0.4, 1])
				expect(glsl.diffuseSource(tau, 0.6, 5, 0.7, deck)).toBeCloseTo(
					diffuseSource(tau, 0.6, 5, 0.7, deck),
					6
				);
			for (const rise of [-1, -0.1, 0, 0.15, 1])
				expect(glsl.groundThrough(tau, rise)).toBeCloseTo(groundThrough(tau, rise), 9);
			for (const dense of [0, 0.4, 1]) {
				for (const mu0 of [0.05, 0.5, 1]) {
					const twin = glsl.sunDepths(tau, 0.7, mu0, dense) as number[];
					const [single, diffuse] = sunDepths(tau, 0.7, mu0, dense);
					expect(twin[0]).toBeCloseTo(single, 9);
					expect(twin[1]).toBeCloseTo(diffuse, 9);
				}
			}
		}
	});
});
