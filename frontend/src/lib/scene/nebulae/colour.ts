/**
 * The colour of a nebula's light, line by line, in the two modes of the pill.
 *
 * - `narrowband` (the default): a fixed colour per line, the Hubble palette of
 *   survey pictures. [S II] is red, H-alpha green, [O III] blue. [N II] goes
 *   with [S II] and H-beta with H-alpha, as in many Hubble pictures of
 *   planetary nebulae.
 * - `true`: each line's colour through the eye's colour matching (CIE 1931),
 *   in the glow's colour space, as the glow takes H-alpha (`lines.rgb` of the
 *   export).
 *
 * In both, a line's display flux per erg cm⁻² s⁻¹ (`display_per_cgs`, through
 * the Gaia G response) times its colour, the largest channel at 1, gives its
 * light in the stars' unit. So a mode keeps a line's largest channel, not its
 * luminance: H-alpha in narrowband green looks about 3.4 times as bright as in
 * true red (0.715 / 0.213 in linear sRGB). Luminance cannot be kept across
 * the palettes: [O III] in pure blue would need about 10 times its channel's
 * full value. The glow itself stays in true colour.
 */

import type { ShapeBand } from '#lib/fetch/extrasolar/nebulae.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { BANDS, type Bands } from '#lib/scene/glow/regions.ts';

export type NebulaColour = 'narrowband' | 'true';

/** `make` in each colour; null where either is null. */
export function inEachColour<T>(
	make: (mode: NebulaColour) => T | null
): Record<NebulaColour, T> | null {
	const narrowband = make('narrowband');
	const trueColour = make('true');
	return narrowband && trueColour ? { narrowband, true: trueColour } : null;
}

/** A line as the export gives it (`shapes.lines` of `metadata.json`). */
export interface LineInfo {
	display_per_cgs: number;
	rgb: Vec3;
	k: number;
}

export type LineTable = Readonly<Record<string, LineInfo>>;

const RED: Vec3 = [1, 0, 0];
const GREEN: Vec3 = [0, 1, 0];
const BLUE: Vec3 = [0, 0, 1];

/** The narrowband colour of each line's ion, by the part of its ID before `_`. */
const NARROWBAND: Readonly<Record<string, Vec3>> = {
	sii: RED,
	nii: RED,
	halpha: GREEN,
	hbeta: GREEN,
	oiii: BLUE
};

/** The ion of a line ID: `nii` for `nii_6584`. */
export const ionOf = (line: string): string => line.split('_')[0];

/** The light of 1 erg cm⁻² s⁻¹ in `line` (R, G, B display flux); null for a
 *  line the table or the palette lacks. */
export function lineLight(table: LineTable, line: string, mode: NebulaColour): Vec3 | null {
	const info = table[line];
	const colour = mode === 'true' ? info?.rgb : NARROWBAND[ionOf(line)];
	if (!info || !colour) return null;
	return colour.map((c) => c * info.display_per_cgs) as Vec3;
}

/** A band of lines with one flux: its light per erg cm⁻² s⁻¹ and its K, the
 *  mean of its lines as the export takes the band's extinction. Null when a
 *  line is not known. */
export function bandLight(
	table: LineTable,
	lines: readonly string[],
	mode: NebulaColour
): { light: Vec3; k: number } | null {
	if (lines.length === 0) return null;
	const light: Vec3 = [0, 0, 0];
	let k = 0;
	for (const line of lines) {
		const each = lineLight(table, line, mode);
		if (!each) return null;
		for (let c = 0; c < 3; c++) light[c] += each[c] / lines.length;
		k += table[line].k / lines.length;
	}
	return { light, k };
}

/** Whether the renderer draws each band of a shape: one of the first `BANDS`,
 *  with a total of light, and every line known in both modes. */
export function drawnBands(bands: readonly ShapeBand[], table: LineTable): boolean[] {
	return bands.map(
		(band, b) =>
			b < BANDS &&
			(band.total?.flux_cgs ?? 0) > 0 &&
			!!bandLight(table, band.lines, 'true') &&
			!!bandLight(table, band.lines, 'narrowband')
	);
}

/**
 * The bands of the nebulae's sprites. A sprite's weight is its R + G + B
 * display flux in true colour; `ratios` are the energies of its lines over
 * H-alpha (`shapes.sprite_lines`). One band per ion, each at the flux-weighted
 * K of its lines. Null when a line is not known.
 */
export function spriteBands(
	table: LineTable,
	ratios: Readonly<Record<string, number>>,
	mode: NebulaColour
): Bands | null {
	let total = 0;
	const ions = new Map<string, { colour: Vec3; k: number; flux: number }>();
	for (const [line, ratio] of Object.entries(ratios)) {
		const seen = lineLight(table, line, 'true');
		const shown = lineLight(table, line, mode);
		if (!seen || !shown) return null;
		total += ratio * (seen[0] + seen[1] + seen[2]);
		const ion = ions.get(ionOf(line)) ?? { colour: [0, 0, 0], k: 0, flux: 0 };
		for (let c = 0; c < 3; c++) ion.colour[c] += ratio * shown[c];
		const flux = ratio * table[line].display_per_cgs;
		ion.k += flux * table[line].k;
		ion.flux += flux;
		ions.set(ionOf(line), ion);
	}
	const bands = [...ions.values()];
	return {
		colour: bands.map((b) => b.colour.map((c) => c / total) as Vec3),
		k: bands.map((b) => b.k / b.flux),
		observed: bands.map(() => false)
	};
}
