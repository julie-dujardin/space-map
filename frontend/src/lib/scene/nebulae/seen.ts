/**
 * Whether a change of the nebulae's colour would show, for the colour pill: a
 * sprite or a shape's Gaussian in the view lifts a pixel over SEEN_LEVEL in
 * either colour. Either counts, so the pill stays to switch back. The light is
 * the glow's (`regions.ts`): dimmed by the dust from the camera, each axis at
 * least a pixel, through the curve `1 - exp(-x)`. The slant and the stretch
 * off the view's axis are left out: they matter only at the view's edge.
 */

import { MathUtils } from 'three';
import { MAG_LN } from '#lib/scene/dust/extinction.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { NebulaGlow } from '#lib/scene/glow/milky-way.ts';
import { AT_TEN_PC, BANDS, type Bands } from '#lib/scene/glow/regions.ts';
import type { NebulaColour } from './colour';
import type { ShapeDraw, ViewCone } from './shapes';

/** A pixel shows once the curve lifts it this far over black. */
const SEEN_LEVEL = 0.03;
/** The light before the curve that reaches SEEN_LEVEL. */
const SEEN_PEAK = -Math.log(1 - SEEN_LEVEL);
/** A sprite whose larger sigma is under this many pixels draws at the
 *  glow's one-pixel floor, a dot like a star. */
const SEEN_SIGMA_PX = 1;
/** A sprite's weight is the same in every band. */
const EVERY_BAND = new Float64Array(BANDS).fill(1);

/** The view: the camera on tree axes (pc from the barycentre), the view's
 *  cone, pixels per radian at its centre, and how the glow draws nebulae. */
export interface SeenView {
	cam: Vec3;
	cone: ViewCone;
	pxPerRad: number;
	glow: NebulaGlow;
}

/** Each colour's light at a place (tree axes, pc): per band its RGB at 10 pc
 *  per unit of weight, dimmed by `dust` from the camera, or undimmed. */
function dimmedLight(
	colours: Record<NebulaColour, Bands>,
	dust: NebulaGlow['dust'] | null,
	at: Vec3
): Float64Array[] {
	const all = Object.values(colours);
	const camera = dust?.columnTo(at) ?? 0;
	const observed = all.some((bands) => bands.observed.some(Boolean));
	const sun = dust && observed ? dust.columnTo(at, true) : 0;
	return all.map(({ colour, k, observed }) => {
		const out = new Float64Array(3 * BANDS);
		colour.forEach((rgb, b) => {
			// A band seen from the Sun holds the Sun's dust already.
			const kept = Math.exp(-MAG_LN * k[b] * (camera - (observed[b] ? sun : 0)));
			for (let c = 0; c < 3; c++) out[3 * b + c] = rgb[c] * kept;
		});
		return out;
	});
}

/** The brightest channel in any colour of the Gaussian whose `BANDS` weights
 *  start at `from`. */
function brightest(
	light: readonly Float64Array[],
	weights: ArrayLike<number>,
	from: number
): number {
	let most = 0;
	for (const rgb of light) {
		for (let c = 0; c < 3; c++) {
			let sum = 0;
			for (let b = 0; b < BANDS; b++) sum += weights[from + b] * rgb[3 * b + c];
			most = Math.max(most, sum);
		}
	}
	return most;
}

/** Whether a Gaussian whose brightest channel is `flux` at 10 pc, `d` pc away
 *  with variances `major`, `minor` on screen (px²), lifts its peak pixel over
 *  SEEN_LEVEL. */
function shows(flux: number, d: number, major: number, minor: number, view: SeenView): boolean {
	const area = 2 * Math.PI * Math.sqrt(Math.max(major, 1) * Math.max(minor, 1));
	const peak = ((flux * AT_TEN_PC) / (d * d)) * view.glow.gain * view.pxPerRad ** 2;
	return peak / area >= SEEN_PEAK;
}

/**
 * Whether a sprite shows: its `colours`, its weight `light`, its place (tree
 * axes, pc), `d` pc away, its variances on screen (px², larger first), and
 * the share of its light that its fades keep.
 */
export function spriteShows(
	colours: Record<NebulaColour, Bands>,
	light: number,
	place: Vec3,
	d: number,
	[major, minor]: readonly [number, number],
	kept: number,
	view: SeenView
): boolean {
	if (major < SEEN_SIGMA_PX ** 2) return false;
	const flux = (dust: NebulaGlow['dust'] | null) =>
		light * kept * brightest(dimmedLight(colours, dust, place), EVERY_BAND, 0);
	// A sprite's bands hold no Sun's dust, so the dust only dims: the cheap
	// test without it rules most out.
	return (
		shows(flux(null), d, major, minor, view) && shows(flux(view.glow.dust), d, major, minor, view)
	);
}

const _axes = new Float64Array(9);

/** The cross product of the vectors at `i` and `j` in `v`, along (nx, ny, nz). */
function crossAlong(v: Float64Array, i: number, j: number, nx: number, ny: number, nz: number) {
	const cx = v[i + 1] * v[j + 2] - v[i + 2] * v[j + 1];
	const cy = v[i + 2] * v[j] - v[i] * v[j + 2];
	const cz = v[i] * v[j + 1] - v[i + 1] * v[j];
	return nx * cx + ny * cy + nz * cz;
}

/**
 * Whether a shape shows: one of its Gaussians in the view's cone. A shape
 * draws only once it is several pixels wide, so it takes no test of size.
 * The dust is read once, at its origin.
 */
export function shapeShows(draw: ShapeDraw, view: SeenView): boolean {
	if (draw.share <= 0) return false;
	const { cam, cone, pxPerRad } = view;
	const light = dimmedLight(draw.colours, view.glow.dust, draw.origin);
	const e = draw.frame.elements;
	const o = draw.origin;
	const { at, axes, weights } = draw.set;
	const n = at.length / 3;
	for (let g = 0; g < n; g++) {
		const x = at[3 * g];
		const y = at[3 * g + 1];
		const z = at[3 * g + 2];
		const vx = o[0] + e[0] * x + e[3] * y + e[6] * z - cam[0];
		const vy = o[1] + e[1] * x + e[4] * y + e[7] * z - cam[1];
		const vz = o[2] + e[2] * x + e[5] * y + e[8] * z - cam[2];
		const d = Math.hypot(vx, vy, vz);
		if (vx * cone.axis[0] + vy * cone.axis[1] + vz * cone.axis[2] < d * cone.cosHalf) continue;
		const nx = vx / d;
		const ny = vy / d;
		const nz = vz / d;
		let sigma2 = 0;
		let trace = 0;
		for (let j = 0; j < 3; j++) {
			const ax = axes[9 * g + 3 * j];
			const ay = axes[9 * g + 3 * j + 1];
			const az = axes[9 * g + 3 * j + 2];
			const tx = (_axes[3 * j] = e[0] * ax + e[3] * ay + e[6] * az);
			const ty = (_axes[3 * j + 1] = e[1] * ax + e[4] * ay + e[7] * az);
			const tz = (_axes[3 * j + 2] = e[2] * ax + e[5] * ay + e[8] * az);
			const length2 = tx * tx + ty * ty + tz * tz;
			const along = tx * nx + ty * ny + tz * nz;
			sigma2 = Math.max(sigma2, length2);
			trace += length2 - along * along;
		}
		const kept = MathUtils.smoothstep(d / Math.sqrt(sigma2), 1, 3);
		if (kept <= 0) continue;
		// The determinant of the covariance across the line of sight: the sum
		// of the squares of the axes' cross products along it (Cauchy-Binet).
		const det =
			crossAlong(_axes, 0, 3, nx, ny, nz) ** 2 +
			crossAlong(_axes, 3, 6, nx, ny, nz) ** 2 +
			crossAlong(_axes, 6, 0, nx, ny, nz) ** 2;
		const mean = trace / 2;
		const spread = Math.sqrt(Math.max(mean * mean - det, 0));
		const toPx = (pxPerRad / d) ** 2;
		const flux = draw.share * kept * brightest(light, weights, BANDS * g);
		if (shows(flux, d, (mean + spread) * toPx, Math.max(mean - spread, 0) * toPx, view)) {
			return true;
		}
	}
	return false;
}
