import { DataUtils } from 'three';
import { describe, expect, it } from 'vitest';
import { planckianRgb } from './colour';
import { galaxyColours, galaxyLight, galaxyLightTexture } from './galaxy-light';
import table from './galaxy-light.json';

/** Comoving distance (Mpc) of redshift `z`, from the table's own rows. */
function comovingOf(z: number): number {
	const [first, last, count] = table.dc_mpc;
	const j = table.z.findIndex((v) => v >= z);
	const t = (z - table.z[j - 1]) / (table.z[j] - table.z[j - 1]);
	return first + ((last - first) * (j - 1 + t)) / (count - 1);
}

describe('galaxy light', () => {
	it.each([
		// An E (Fukugita et al. 1995), an Im, and the Milky Way (Licquia,
		// Newman & Bershady 2015).
		[0.77, 4880],
		[0.2, 7800],
		[0.682, 5190]
	])('gives rest g − r %f the colour temperature %f K nearby', (gr, kelvin) => {
		const { cct, dimming } = galaxyLight(gr);
		expect(Math.abs(cct - kelvin)).toBeLessThan(10);
		expect(dimming).toBe(0);
	});

	it('reddens and dims a red galaxy at z 0.5 by 5 log10(1 + z) + K_V', () => {
		const { cct, dimming } = galaxyLight(0.77, comovingOf(0.5));
		// The redshifted SEDs of Brown et al. 2014: 2,961 K and K_V 1.34.
		expect(Math.abs(cct - 2961)).toBeLessThan(40);
		expect(dimming).toBeCloseTo(5 * Math.log10(1.5) + 1.34, 1);
	});

	it('dims a blue galaxy less than a red one', () => {
		const far = comovingOf(1);
		expect(galaxyLight(0.22, far).dimming).toBeLessThan(galaxyLight(0.77, far).dimming - 2);
	});

	it('keeps the edge values past the table', () => {
		const [, last] = table.dc_mpc;
		expect(galaxyLight(3, 2 * last)).toEqual(galaxyLight(table.gr[1], last));
		expect(galaxyLight(-1)).toEqual(galaxyLight(table.gr[0]));
	});

	it('writes the colour and the dimming of each table cell into the texture', () => {
		const texture = galaxyLightTexture();
		const [lo, hi, steps] = table.gr;
		const data = texture.image.data as Uint16Array;
		for (const [i, j] of [
			[0, 0],
			[30, 20],
			[steps - 1, table.dc_mpc[2] - 1]
		]) {
			const gr = lo + ((hi - lo) * i) / (steps - 1);
			const dc = (table.dc_mpc[1] * j) / (table.dc_mpc[2] - 1);
			const { cct, dimming } = galaxyLight(gr, dc);
			const k = 4 * (j * steps + i);
			const cell = [...data.subarray(k, k + 4)].map((h) => DataUtils.fromHalfFloat(h));
			const rgb = planckianRgb(cct, [0, 0, 0]);
			for (let c = 0; c < 3; c++) expect(cell[c]).toBeCloseTo(rgb[c], 2);
			expect(cell[3]).toBeCloseTo(dimming, 2);
		}
	});
});

describe('galaxy colours', () => {
	it('draws an E orange, an Im blue-white, and no colour white', () => {
		const out = galaxyColours(new Float32Array([0.77, 0.2, NaN]), new Uint8Array(9));
		const [early, irregular, none] = [0, 3, 6].map((i) => [...out.subarray(i, i + 3)]);
		expect(early[0]).toBe(255);
		expect(early[2]).toBeLessThan(early[1]);
		expect(irregular[2]).toBe(255);
		expect(irregular[0]).toBeLessThan(255);
		expect(none).toEqual([255, 255, 255]);
	});
});
