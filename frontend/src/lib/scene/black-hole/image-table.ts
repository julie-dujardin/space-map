/**
 * Where a static observer sees a far point source about a Schwarzschild black
 * hole: source direction to image direction, the inverse of `traceRay`.
 *
 * `beta` is the angle of the source from the hole's centre, `theta` the angle
 * of an image from it. The primary image is on the source's side with
 * `theta − bend(theta) = beta`. The secondary is on the other side with
 * `bend(theta) − theta = beta`. Images of rays that wind once or more are
 * left out. An image's flux over the source's is `sin θ / sin β · dθ/dβ`.
 *
 * `starImages` is the reference, in doubles. `imageTable` holds both images
 * as corrections to the point lens of the weak field (`pointImages`), for
 * the vertex shaders: `bhStarImages` in `image-glsl.ts` reads it, and
 * `tableImages` is the same code on the CPU.
 */
import { NEAREST_OBSERVER, shadowAngle, traceRay } from './geodesic.ts';

export const IMAGE_COLUMNS = 96;
export const IMAGE_ROWS = 96;
/** `u = 1 / r` of the last row. */
export const IMAGE_U_MAX = 1 / NEAREST_OBSERVER;
/** Panels of each integral of the table's build, and their longest span:
 *  the bend to 1e-7, a float32's worth. */
const TABLE_PANELS = 3;
const TABLE_SPAN = 1;
/** Step of the numeric slope, in the solver's variable. */
const SLOPE_STEP = 1e-4;

export interface StarImages {
	/** Angle of each image from the hole's centre: the primary, then the secondary. */
	theta: [number, number];
	/** Flux of each image over the source's. Infinity for a source on the axis. */
	magnification: [number, number];
}

/** `[theta, dtheta/dtarget]` of the escaping view ray with `theta − bend(theta) = target`.
 *  `panels`, `span`: those of `traceRay`. */
function solveImage(
	r: number,
	edge: number,
	target: number,
	guess: number,
	panels?: number,
	span?: number
): [number, number] {
	// theta = edge + exp(s): the bend is near linear in s at the shadow's edge.
	const top = Math.log(Math.PI - edge);
	const residual = (s: number): number => {
		const theta = edge + Math.exp(s);
		const ray = traceRay(r, theta, panels, span);
		return ray.captured ? -Infinity : theta - ray.bend - target;
	};
	let hi = top - SLOPE_STEP;
	if (residual(hi) <= 0) {
		// The image is at the far pole or next to it, where the bend is linear.
		const k = SLOPE_STEP * (Math.PI - edge);
		const near = traceRay(r, Math.PI - k, panels, span).bend;
		const far = traceRay(r, Math.PI - 2 * k, panels, span).bend;
		const slope = 1 / (1 + (4 * near - far) / (2 * k));
		return [Math.PI - (Math.PI - target) * slope, slope];
	}
	let lo = top - 40;
	let s = Math.min(Math.max(guess, lo + 1), hi);
	for (let i = 0; i < 80; i++) {
		const value = residual(s);
		const slope = (residual(s + SLOPE_STEP) - residual(s - SLOPE_STEP)) / (2 * SLOPE_STEP);
		if (value < 0) lo = s;
		else hi = s;
		let next = s - value / slope;
		const newton = next >= lo && next <= hi;
		if (!newton) next = 0.5 * (lo + hi);
		// A Newton step this short leaves an error of its square.
		const done = newton ? Math.abs(next - s) < 1e-6 : hi - lo < 1e-13;
		if (done && slope > 0 && slope < Infinity) {
			return [edge + Math.exp(next), Math.exp(s) / slope];
		}
		s = next;
	}
	throw new RangeError(`no image at r = ${r}, target = ${target}`);
}

/** The solver's variable for an image at `theta`. */
function solverGuess(theta: number, edge: number): number {
	return Math.log(Math.max(theta - edge, 1e-12));
}

/** Flux of an image over the source's. `slope`: dθ/dβ of the image. */
function imageFlux(theta: number, slope: number, beta: number): number {
	// At the far pole both sines go to 0 and their ratio to the slope.
	if (Math.PI - beta < 1e-9 && Math.PI - theta < 1e-6) return slope * slope;
	return (Math.sin(theta) / Math.sin(beta)) * slope;
}

/**
 * The two images of a far source at `beta` (rad, 0 to π) from the hole's
 * centre, for a static observer at `r` Schwarzschild radii.
 */
export function starImages(r: number, beta: number): StarImages {
	const edge = shadowAngle(r);
	const ring = Math.sqrt(2 / r);
	const root = Math.sqrt(beta * beta + 4 * ring * ring);
	const primary = solveImage(r, edge, beta, solverGuess(0.5 * (beta + root), edge));
	const secondary = solveImage(
		r,
		edge,
		-beta,
		solverGuess((2 * ring * ring) / (beta + root), edge)
	);
	return {
		theta: [primary[0], secondary[0]],
		magnification: [
			imageFlux(primary[0], primary[1], beta),
			imageFlux(secondary[0], secondary[1], beta)
		]
	};
}

/** `u` of a row coordinate `v` in [0, 1]. Dense at both ends: the corrections
 *  go as `√u` far from the hole and as `√(1 − u)` at the horizon. */
function rowU(v: number): number {
	return IMAGE_U_MAX * Math.sin(0.5 * Math.PI * v) ** 2;
}

/** Row coordinate of `u`. */
export function imageRow(u: number): number {
	return (2 / Math.PI) * Math.asin(Math.sqrt(Math.min(u / IMAGE_U_MAX, 1)));
}

/** Column coordinate of a source at `beta`: `beta / (beta + ring)`, with 1 at
 *  the far pole. `ring = √(2u)`, the Einstein angle of the weak field. */
export function imageColumn(beta: number, ring: number): number {
	return (beta * (Math.PI + ring)) / (Math.max(beta + ring, 1e-30) * Math.PI);
}

/**
 * The point lens with ring angle `ring`: each image's angle, and its flux
 * times `beta`. The primary's ring is squeezed by `(β/2) · cot(β/2)`, β that
 * of `squeezeAt`: its shift is then the weak field's `u · cot(β/2)` at any
 * angle from the hole.
 */
function pointImages(
	beta: number,
	ring: number,
	squeezeAt = beta
): [number, number, number, number] {
	const ring2 = ring * ring;
	const half = 0.5 * squeezeAt;
	const squeezed =
		ring2 * (half < 0.05 ? 1 - (half * half) / 3 : (half * Math.cos(half)) / Math.sin(half));
	const primary = 0.5 * (beta + Math.sqrt(beta * beta + 4 * squeezed));
	const secondary = (2 * ring2) / Math.max(beta + Math.sqrt(beta * beta + 4 * ring2), 1e-30);
	const p = squeezed / Math.max(primary * primary, 1e-30);
	const q = (secondary * secondary) / Math.max(ring2, 1e-30);
	return [primary, secondary, primary / (1 + p), (secondary * q) / (1 + q)];
}

let table: Float32Array | null = null;

/**
 * The table, row by row from `u = 0`, four values a texel:
 * - the primary's angle over the point lens's, less 1;
 * - the primary's flux over the point lens's and over `1 − u`;
 * - the same two for the secondary, its flux also times `sin β / β`.
 * The row `u = 0` is the point lens itself.
 */
export function imageTable(): Float32Array {
	if (table) return table;
	const columns = IMAGE_COLUMNS;
	table = new Float32Array(columns * IMAGE_ROWS * 4);
	for (let i = 0; i < columns; i++) table.set([0, 1, 0, 1], i * 4);
	for (let j = 1; j < IMAGE_ROWS; j++) {
		const u = rowU(j / (IMAGE_ROWS - 1));
		const r = 1 / u;
		const edge = shadowAngle(r);
		const ring = Math.sqrt(2 * u);
		let guess = [solverGuess(ring, edge), solverGuess(ring, edge)];
		for (let i = 0; i < columns; i++) {
			const x = i / (columns - 1);
			const beta =
				i === columns - 1 ? Math.PI : (x * Math.PI * ring) / (Math.PI + ring - x * Math.PI);
			const primary = solveImage(r, edge, beta, guess[0], TABLE_PANELS, TABLE_SPAN);
			const secondary = solveImage(r, edge, -beta, guess[1], TABLE_PANELS, TABLE_SPAN);
			guess = [solverGuess(primary[0], edge), solverGuess(secondary[0], edge)];
			const point = pointImages(beta, ring);
			// sin θ / sin β · β of the primary, with its limits at the poles.
			let lever = Math.sin(primary[0]);
			if (i === columns - 1) lever = primary[1] * Math.PI;
			else if (i > 0) lever *= beta / Math.sin(beta);
			table.set(
				[
					primary[0] / point[0] - 1,
					(lever * primary[1]) / (point[2] * (1 - u)),
					secondary[0] / point[1] - 1,
					(Math.sin(secondary[0]) * secondary[1]) / (point[3] * (1 - u))
				],
				(j * columns + i) * 4
			);
		}
	}
	return table;
}

export interface LensSetting {
	/** Share of the table's correction, 0 to 1. At 0 the lens is the point lens. */
	table: number;
	/** Share of the lens that the source is behind: 1 for a far source, 0 for
	 *  one no farther than the hole. */
	reach: number;
	/** Angle (rad) of the source's drawn radius. An image has the flux of a
	 *  source this much farther from the axis: finite on the axis, and the
	 *  source's own where there is no lens. */
	soft: number;
}

/**
 * `bhStarImages` of `image-glsl.ts` in doubles, the table read as the shader
 * reads it: both images of a source at `beta` for an observer at `u = 1 / r`.
 * The secondary's angle is toward the far side of the hole.
 */
export function tableImages(u: number, beta: number, setting: LensSetting): StarImages {
	const ring = Math.sqrt(2 * u * setting.reach);
	const [primary, secondary] = pointImages(beta, ring);
	const theta: [number, number] = [primary, secondary];
	const wide = Math.hypot(beta, setting.soft);
	const lever = pointImages(wide, ring, beta).slice(2);
	const share = setting.table * setting.reach;
	if (share > 0) {
		const values = imageTable();
		const fx = imageColumn(beta, Math.sqrt(2 * u)) * (IMAGE_COLUMNS - 1);
		const fy = imageRow(u) * (IMAGE_ROWS - 1);
		const i = Math.min(Math.floor(fx), IMAGE_COLUMNS - 2);
		const j = Math.min(Math.floor(fy), IMAGE_ROWS - 2);
		const read = (k: number): number => {
			const at = (j * IMAGE_COLUMNS + i) * 4 + k;
			const next = at + IMAGE_COLUMNS * 4;
			const low = values[at] + (values[at + 4] - values[at]) * (fx - i);
			const high = values[next] + (values[next + 4] - values[next]) * (fx - i);
			return low + (high - low) * (fy - j);
		};
		theta[0] *= 1 + share * read(0);
		theta[1] *= 1 + share * read(2);
		lever[0] *= 1 + share * (read(1) * (1 - u) - 1);
		lever[1] *= 1 + share * (read(3) * (1 - u) - 1);
	}
	return {
		theta,
		magnification: [lever[0] / wide, lever[1] / Math.hypot(Math.sin(beta), setting.soft)]
	};
}
