/**
 * The level-1 shape of a galaxy, from the shape file of its `gx` node
 * (`docs/export-format/extrasolar.md`, "Shapes"): how its sprite takes the
 * light of its point, and how its tilt dims it.
 *
 * Handover. `px` is the galaxy's half-light diameter in CSS px. The sprite
 * takes the point's light from SPRITE_FROM_PX to SPRITE_FULL_PX, so the total
 * light stays the same. A half-light diameter of 1 px is a D25 of about 2 px
 * for an exponential disc. Past SPRITE_FULL_PX the light grows by
 * (px / SPRITE_FULL_PX)^SPRITE_GROWTH_POWER over the point's, so it goes as
 * the flux and the surface brightness stays the same.
 *
 * Tilt. A dusty disc is fainter edge-on. Driver et al. 2008 (ApJ 678, L101)
 * give the attenuation of the disc and of the bulge as a function of
 * 1 − cos i, from which the brightness of the row was measured at Earth's
 * inclination. The camera sees it at its own, so the row takes the
 * difference. Their g and r coefficients are interpolated to V here.
 */

import { DataUtils } from 'three';
import type { Container } from '#lib/fetch/extrasolar/container.ts';

/** Half-light diameter (CSS px) where the sprite starts to take the light. */
export const SPRITE_FROM_PX = 1;
/** Where the sprite holds all of it. */
export const SPRITE_FULL_PX = 2;
/** 2 (1 − CONTRAST) of the point law (`material.ts`). */
export const SPRITE_GROWTH_POWER = 0.5;

/** Broad types of the shape file. */
export const TYPE_ELLIPTICAL = 1;
const DUSTY_TYPES = new Set([3, 4, 5]);
/** Flag: the orientation is from the ID hash. */
export const TILT_GUESSED = 8;
/** Flag: the galaxy has an image (`galaxy-card.ts`). */
export const HAS_IMAGE = 128;
/** The bulge's n and Re / h bytes: 2^(b / LOG_STEPS − low). */
const LOG_STEPS = 32;
const INDEX_LOW = 3;
const RATIO_LOW = 6;

/** Driver et al. 2008, Table 1: g and r, linear in wavelength to V (551 nm
 *  between 477 and 623 nm). */
const DISC_D2 = 1.139;
const DISC_D3 = 2.77;
const BULGE_B2 = 1.31;
const BULGE_B3 = 1.72;

/** Share (0 to 1) of a galaxy's light in its sprite at half-light diameter `px`. */
export function spriteShare(px: number): number {
	const t = Math.min(Math.max((px - SPRITE_FROM_PX) / (SPRITE_FULL_PX - SPRITE_FROM_PX), 0), 1);
	return t * t * (3 - 2 * t);
}

/** The sprite's light over the light the point would draw. */
export function spriteGrowth(px: number): number {
	return Math.max(px / SPRITE_FULL_PX, 1) ** SPRITE_GROWTH_POWER;
}

/** Attenuation (mag) of a disc galaxy at |cos i| `c` with bulge share `bulge`. */
export function tiltAttenuation(c: number, bulge: number): number {
	const t = 1 - Math.min(Math.abs(c), 1);
	const disc = 10 ** (-0.4 * DISC_D2 * t ** DISC_D3);
	const core = 10 ** (-0.4 * BULGE_B2 * t ** BULGE_B3);
	return -2.5 * Math.log10((1 - bulge) * disc + bulge * core);
}

/** `spriteShare`, `spriteGrowth` and `tiltAttenuation`, as above. */
export const GALAXY_SHAPE_GLSL = /* glsl */ `
float galaxySpriteShare(float px) {
	return smoothstep(${SPRITE_FROM_PX.toFixed(1)}, ${SPRITE_FULL_PX.toFixed(1)}, px);
}

float galaxySpriteGrowth(float px) {
	return pow(max(px / ${SPRITE_FULL_PX.toFixed(1)}, 1.0), ${SPRITE_GROWTH_POWER.toFixed(3)});
}

float tiltAttenuation(float c, float bulge) {
	float t = 1.0 - min(abs(c), 1.0);
	float disc = exp2(-1.32877 * ${DISC_D2.toFixed(3)} * pow(t, ${DISC_D3.toFixed(3)}));
	float core = exp2(-1.32877 * ${BULGE_B2.toFixed(3)} * pow(t, ${BULGE_B3.toFixed(3)}));
	return -2.5 * log2((1.0 - bulge) * disc + bulge * core) * 0.30103;
}
`;

type Vec3Like = [number, number, number];

/** The unit vector of two octahedral int16 (`structure.octahedral`). */
export function fromOctahedral(u: number, v: number, out: Vec3Like): Vec3Like {
	let x = Math.max(u / 32767, -1);
	let y = Math.max(v / 32767, -1);
	const z = 1 - Math.abs(x) - Math.abs(y);
	const t = Math.max(-z, 0);
	x += x >= 0 ? -t : t;
	y += y >= 0 ? -t : t;
	const n = Math.hypot(x, y, z);
	out[0] = x / n;
	out[1] = y / n;
	out[2] = z / n;
	return out;
}

/** The columns of a node's shape file, row for row with the node. */
export interface ShapeRows {
	rows: number;
	/** Half-light radius along the major axis, pc (comoving); 0 with no shape. */
	radiusPc: Float32Array;
	/** int16 normalized: a disc's normal or an elliptical's major axis (tree
	 *  axes), and in w the bulge share where the tilt dims the light, else −1. */
	tilt: Int16Array;
	/** Disc thickness h_z / h_R, or an elliptical's axis ratio on the sky. */
	thickness: Float32Array;
	bulge: Float32Array;
	/** The bulge's Sérsic n, an elliptical's spheroid's. */
	bulgeIndex: Float32Array;
	/** The bulge's half-light radius over the disc's scale length. */
	bulgeRatio: Float32Array;
	type: Uint8Array;
	/** Rows with a shape and an image. */
	imaged: number[];
	/** Rows with a shape. */
	shaped: number;
	bytes: number;
}

/** The rows of a shape file. */
export function shapeRows(file: Container): ShapeRows {
	const rows = file.rows;
	const radius = file.float16Bits('radius');
	const u = file.int16('normal_u');
	const v = file.int16('normal_v');
	const thickness = file.uint8('thickness');
	const bulge = file.uint8('bulge');
	const bulgeIndex = file.uint8('bulge_index');
	const bulgeRatio = file.uint8('bulge_ratio');
	const type = file.uint8('type');
	const flags = file.uint8('flags');
	const out: ShapeRows = {
		rows,
		radiusPc: new Float32Array(rows),
		tilt: new Int16Array(4 * rows),
		thickness: new Float32Array(rows),
		bulge: new Float32Array(rows),
		bulgeIndex: new Float32Array(rows),
		bulgeRatio: new Float32Array(rows),
		type,
		imaged: [],
		shaped: 0,
		bytes: 0
	};
	const n: Vec3Like = [0, 0, 0];
	for (let i = 0; i < rows; i++) {
		const r = DataUtils.fromHalfFloat(radius[i]) * 1e3;
		if (!(r > 0)) continue;
		out.shaped++;
		out.radiusPc[i] = r;
		if (flags[i] & HAS_IMAGE) out.imaged.push(i);
		fromOctahedral(u[i], v[i], n);
		out.thickness[i] = thickness[i] / 255;
		out.bulge[i] = bulge[i] / 255;
		out.bulgeIndex[i] = 2 ** (bulgeIndex[i] / LOG_STEPS - INDEX_LOW);
		out.bulgeRatio[i] = 2 ** (bulgeRatio[i] / LOG_STEPS - RATIO_LOW);
		const dims = DUSTY_TYPES.has(type[i]) && (flags[i] & TILT_GUESSED) === 0;
		out.tilt[4 * i] = Math.round(n[0] * 32767);
		out.tilt[4 * i + 1] = Math.round(n[1] * 32767);
		out.tilt[4 * i + 2] = Math.round(n[2] * 32767);
		out.tilt[4 * i + 3] = dims ? Math.round(out.bulge[i] * 32767) : -32767;
	}
	out.bytes =
		file.buffer.byteLength +
		out.radiusPc.byteLength +
		out.tilt.byteLength +
		out.thickness.byteLength +
		out.bulge.byteLength +
		out.bulgeIndex.byteLength +
		out.bulgeRatio.byteLength;
	return out;
}
