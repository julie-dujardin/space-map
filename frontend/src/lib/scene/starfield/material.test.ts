import { describe, expect, it } from 'vitest';
import { AU_KM, KM_PER_PC } from '#lib/math/units.ts';
import {
	NIGHT_EXPOSURE,
	illuminanceOfMagnitude,
	starDiscLuminance
} from '#lib/scene/exposure/units.ts';
import { LIGHT_AT_LIMIT, REFERENCE_PIXEL_SR } from '#lib/scene/glow/exposure.ts';
import { BASE_LIMIT_MAG } from './band';
import {
	CLUSTER_GONE_RAD,
	CLUSTER_WHOLE_RAD,
	clusterPointShare,
	exposedDot,
	exposedMags,
	galaxyEnergy,
	galaxyLightUniforms,
	GALAXY_KNEE_MAG,
	starDot,
	starEnergy,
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

/** Sum of a dot's profile `exp(-5 r²)` over the pixel centres of its sprite, at
 *  a sub-pixel offset `(dx, dy)`, times its peak. */
function pixelSum(radiusPx: number, peak: number, dx: number, dy: number): number {
	let sum = 0;
	const reach = Math.ceil(radiusPx) + 1;
	for (let y = -reach; y <= reach; y++) {
		for (let x = -reach; x <= reach; x++) {
			const r2 = ((x + 0.5 - dx) ** 2 + (y + 0.5 - dy) ** 2) / radiusPx ** 2;
			if (r2 <= 1) sum += Math.exp(-5 * r2);
		}
	}
	return sum * peak;
}

describe('a star under the physical exposure', () => {
	it('draws to the skybox limit at the night exposure', () => {
		expect(exposedMags(NIGHT_EXPOSURE, REFERENCE_PIXEL_SR).cut).toBeCloseTo(BASE_LIMIT_MAG, 9);
	});

	it('draws 2.5 mag fainter for each tenfold exposure, and smaller pixels', () => {
		const night = exposedMags(NIGHT_EXPOSURE, REFERENCE_PIXEL_SR);
		expect(exposedMags(NIGHT_EXPOSURE / 10, REFERENCE_PIXEL_SR).cut).toBeCloseTo(
			night.cut - 2.5,
			9
		);
		expect(exposedMags(NIGHT_EXPOSURE, REFERENCE_PIXEL_SR / 10).cut).toBeCloseTo(
			night.cut + 2.5,
			9
		);
	});

	it('has the light of its magnitude: the cut star sends `LIGHT_AT_LIMIT`', () => {
		const { unit, cut } = exposedMags(NIGHT_EXPOSURE, REFERENCE_PIXEL_SR);
		expect(10 ** (0.4 * (unit - cut))).toBeCloseTo(LIGHT_AT_LIMIT, 12);
		const lux = illuminanceOfMagnitude(unit);
		expect((lux * NIGHT_EXPOSURE) / REFERENCE_PIXEL_SR).toBeCloseTo(1, 9);
	});

	it('keeps its light over the pixels for any PSF and place in the pixel', () => {
		for (const psf of [0.6, 1, 2]) {
			for (const light of [0.06, 1, 40]) {
				const { radiusPx, peak } = exposedDot(light, psf, false);
				for (const [dx, dy] of [
					[0, 0],
					[0.5, 0.5],
					[0.3, 0.8]
				]) {
					expect(pixelSum(radiusPx, peak, dx, dy) / light).toBeCloseTo(1, 2);
				}
			}
		}
	});

	it('grows past a peak of 1 with the same light, up to its largest dot', () => {
		const fixed = exposedDot(10, 0.5, false);
		const grown = exposedDot(10, 0.5, true);
		expect(fixed.peak).toBeGreaterThan(1);
		expect(grown.peak).toBeCloseTo(1, 9);
		expect(grown.radiusPx ** 2 * grown.peak).toBeCloseTo(fixed.radiusPx ** 2 * fixed.peak, 9);
		const huge = exposedDot(1e6, 0.5, true);
		expect(huge.radiusPx).toBe(7);
		expect(huge.peak).toBeGreaterThan(1);
		expect(exposedDot(0.1, 0.5, true)).toEqual(exposedDot(0.1, 0.5, false));
	});

	it('sends as a disc the light it sends as a point, at any distance', () => {
		const absMag = 1.4;
		const radiusKm = 1.7 * 695_700;
		const luminance = starDiscLuminance(absMag, radiusKm);
		for (const au of [0.05, 1, 30]) {
			const km = au * AU_KM;
			const pc = km / KM_PER_PC;
			const point = illuminanceOfMagnitude(absMag + 5 * Math.log10(pc / 10));
			expect((luminance * Math.PI * (radiusKm / km) ** 2) / point).toBeCloseTo(1, 9);
		}
	});
});

describe("a galaxy's extended light", () => {
	it('tunes the anchor, growth and gain together', () => {
		const { uGalaxyAnchor, uGalaxyGrowth, uGalaxyGain } = galaxyLightUniforms;
		const defaults = [uGalaxyAnchor.value, uGalaxyGrowth.value, uGalaxyGain.value];
		try {
			uGalaxyAnchor.value = 4;
			uGalaxyGrowth.value = 1;
			uGalaxyGain.value = 3;
			expect(galaxyEnergy(5 * Math.log10(2), 8)).toBeCloseTo(6 * starEnergy(0), 10);
		} finally {
			[uGalaxyAnchor.value, uGalaxyGrowth.value, uGalaxyGain.value] = defaults;
		}
	});
	it('is the point law up to 2 px', () => {
		expect(galaxyEnergy(0.5, 1)).toBe(starEnergy(0.5));
		expect(galaxyEnergy(0.5, 2)).toBe(starEnergy(0.5));
	});

	it('keeps its surface brightness as the camera comes near', () => {
		// Half the distance: 4 times the flux and the area.
		for (const above of [0, GALAXY_KNEE_MAG, 6, 15]) {
			const near = galaxyEnergy(above + 5 * Math.log10(2), 20);
			expect(near / galaxyEnergy(above, 10)).toBeCloseTo(4, 10);
		}
	});

	it('grows slower in surface brightness past the knee', () => {
		const step = (sb: number) => galaxyEnergy(sb + 1, 2) / galaxyEnergy(sb, 2);
		expect(step(GALAXY_KNEE_MAG - 2)).toBeCloseTo(starEnergy(1) / starEnergy(0), 10);
		expect(step(GALAXY_KNEE_MAG + 1)).toBeLessThan(step(GALAXY_KNEE_MAG - 2));
	});
});
