/**
 * Which ground the shadow maps of a launch site cover: pure geometry, kept
 * apart from the maps so it can be tested. All is in metres. The frame of the
 * light has x and y across the sunbeams, and z towards the Sun.
 */

import { Matrix4, Vector3 } from 'three';

export const CASCADES = 4;

/** The square of the light's x and y that one map covers. */
export interface Cascade {
	x: number;
	y: number;
	half: number;
}

/** Least metres that the finest map serves, and that the coarsest one does. */
const FINEST_M = 40;
const COARSEST_M = 4000;
/** What the finest map serves, over the distance of the nearest thing. */
const NEAREST = 1.5;
/** Least ratio of one map to the next. */
const RATIO = 2;
/** Steps that a square moves by, over its side. It is that much wider than what
 *  it serves, so a map stays as it is until the camera is a step away. */
const STEPS = 8;

const UP = new Vector3(0, 1, 0);
const NORTH = new Vector3(0, 0, -1);
const _x = new Vector3();
const _y = new Vector3();

/** Write the turn from the frame of the light to the site's (x east, y up,
 *  z south) for a Sun at the unit vector `sun`. */
export function lightTurn(sun: Vector3, out: Matrix4): Matrix4 {
	const upright = Math.abs(sun.y) > 0.9999 ? NORTH : UP;
	_x.crossVectors(upright, sun).normalize();
	return out.makeBasis(_x, _y.crossVectors(sun, _x), sun);
}

/**
 * The squares for a camera at `eye` that looks along `ahead`, in the frame of
 * the light, finest first. `spread` is the tangent of the angle from the middle
 * of the picture to its corner, `nearest` the distance of the nearest thing.
 *
 * Each holds the whole view up to its own distance, whichever way the camera
 * turns about its axis. Its size goes by steps and its place by whole texels of
 * any map whose side is a multiple of eight, so the edges of shadows stay still
 * while the camera moves.
 */
export function planCascades(
	eye: Vector3,
	ahead: Vector3,
	spread: number,
	nearest: number
): Cascade[] {
	const wanted = Math.max(nearest * NEAREST, FINEST_M);
	const finest = 2 ** (Math.ceil(2 * Math.log2(wanted)) / 2);
	const coarsest = Math.max(COARSEST_M, finest * RATIO ** (CASCADES - 1));
	const ratio = (coarsest / finest) ** (1 / (CASCADES - 1));
	return Array.from({ length: CASCADES }, (_, i) => {
		const reach = finest * ratio ** i;
		// The least ball around the view up to `reach`.
		const middle = Math.min((reach * (1 + spread * spread)) / 2, reach);
		const radius = spread < 1 ? middle : reach * spread;
		const half = (radius * STEPS) / (STEPS - 1);
		const step = (2 * half) / STEPS;
		const place = (axis: 'x' | 'y') => Math.round((eye[axis] + ahead[axis] * middle) / step) * step;
		return { x: place('x'), y: place('y'), half };
	});
}

/** The least and the greatest z of `boxes`, each its least corner and then its
 *  greatest in the site's frame, for a Sun at the unit vector `sun`. */
export function depthRange(boxes: Iterable<number[]>, sun: Vector3): { low: number; high: number } {
	let low = Infinity;
	let high = -Infinity;
	for (const box of boxes) {
		let least = 0;
		let most = 0;
		[sun.x, sun.y, sun.z].forEach((way, k) => {
			const a = way * box[k];
			const b = way * box[k + 3];
			least += Math.min(a, b);
			most += Math.max(a, b);
		});
		low = Math.min(low, least);
		high = Math.max(high, most);
	}
	return { low, high };
}
