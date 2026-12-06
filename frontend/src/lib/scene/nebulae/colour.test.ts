import { describe, expect, it } from 'vitest';
import { bandLight, lineLight, spriteBands, type LineTable } from './colour';

/** The export's lines (`emission/lines.py`, `line_table`). */
const TABLE: LineTable = {
	halpha: { display_per_cgs: 9.271303e4, rgb: [1, 0, 0], k: 0.796 },
	nii_6584: { display_per_cgs: 9.305623e4, rgb: [1, 0, 0], k: 0.7918 },
	nii_6548: { display_per_cgs: 9.248748e4, rgb: [1, 0, 0], k: 0.799 },
	hbeta: { display_per_cgs: 6.039621e4, rgb: [0, 0.53097, 1], k: 1.2237 },
	sii_6716: { display_per_cgs: 9.489931e4, rgb: [1, 0, 0], k: 0.7623 },
	sii_6731: { display_per_cgs: 9.518841e4, rgb: [1, 0, 0], k: 0.7599 },
	oiii_5007: { display_per_cgs: 1e5, rgb: [0.2, 1, 0.1], k: 1.1 }
};
const RATIOS = { halpha: 1, nii_6584: 0.25, nii_6548: 0.25 / 3, hbeta: 1 / 2.87 };

describe('the colour of a nebula’s lines', () => {
	it('in narrowband, the Hubble palette: [S II] and [N II] red, H I green, [O III] blue', () => {
		const colour = (line: string) => lineLight(TABLE, line, 'narrowband')!.map(Math.sign);
		expect(colour('sii_6716')).toEqual([1, 0, 0]);
		expect(colour('nii_6584')).toEqual([1, 0, 0]);
		expect(colour('halpha')).toEqual([0, 1, 0]);
		expect(colour('hbeta')).toEqual([0, 1, 0]);
		expect(colour('oiii_5007')).toEqual([0, 0, 1]);
	});

	it('in true colour, the export’s colour, each times its display flux', () => {
		expect(lineLight(TABLE, 'hbeta', 'true')).toEqual([0, 0.53097 * 6.039621e4, 6.039621e4]);
		expect(lineLight(TABLE, 'neiii_3869', 'true')).toBeNull();
	});

	it('take a band as the mean of its lines, its K the mean of theirs', () => {
		const band = bandLight(TABLE, ['sii_6716', 'sii_6731'], 'narrowband')!;
		expect(band.light[0]).toBeCloseTo((9.489931e4 + 9.518841e4) / 2, 6);
		expect(band.light.slice(1)).toEqual([0, 0]);
		expect(band.k).toBeCloseTo((0.7623 + 0.7599) / 2, 12);
		expect(bandLight(TABLE, ['halpha', 'xx_1'], 'true')).toBeNull();
	});

	it('light a sprite in true colour as the glow lights its lines, one band per ion', () => {
		const bands = spriteBands(TABLE, RATIOS, 'true')!;
		expect(bands.colour).toHaveLength(3);
		const sum = [0, 1, 2].map((c) => bands.colour.reduce((t, b) => t + b[c], 0));
		// The glow's emission colour (`lines.COLOUR`), rows summing to 1.
		expect(sum[0]).toBeCloseTo(0.793347, 5);
		expect(sum[1]).toBeCloseTo(0.071671, 5);
		expect(sum[2]).toBeCloseTo(0.134982, 5);
		expect(bands.k[0]).toBe(0.796);
		const nii =
			(0.25 * 9.305623e4 * 0.7918 + (0.25 / 3) * 9.248748e4 * 0.799) /
			(0.25 * 9.305623e4 + (0.25 / 3) * 9.248748e4);
		expect(bands.k[1]).toBeCloseTo(nii, 12);
		expect(bands.k[2]).toBe(1.2237);
		expect(bands.observed).toEqual([false, false, false]);
	});

	it('keep each ion’s brightest channel in narrowband, its colour moved', () => {
		const peak = (mode: 'true' | 'narrowband') =>
			spriteBands(TABLE, RATIOS, mode)!.colour.map((b) => Math.max(...b));
		peak('narrowband').forEach((p, i) => expect(p).toBeCloseTo(peak('true')[i], 12));
		const [halpha, nii, hbeta] = spriteBands(TABLE, RATIOS, 'narrowband')!.colour;
		expect(halpha).toEqual([0, halpha[1], 0]);
		expect(nii).toEqual([nii[0], 0, 0]);
		expect(hbeta).toEqual([0, hbeta[1], 0]);
	});
});
