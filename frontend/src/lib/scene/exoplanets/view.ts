/**
 * Where a link to a planetary system puts the camera: about four outer
 * orbits from the target, 45° above the system's plane, on the side of the
 * Sun. Most systems are edge-on as seen from the Sun, so from home the
 * orbits would show as lines. A black hole whose disk frames it is seen from
 * near the pole of its pair (`poleView`).
 */

import { AU_SCALE } from '#lib/math/units.ts';
import { cartesianToSpherical } from '#lib/math/spherical.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';

/** Camera distance of a link, in outer orbits. */
export const FRAME_OUTER_ORBITS = 4;
/** Camera height above the system's plane. */
export const FRAME_ELEVATION_DEG = 45;
/** Camera height above a pair's plane that looks from near its pole. Off the
 *  pole itself, which for a pair in the ecliptic is the scene's up, about
 *  which the camera has no roll. */
export const POLE_ELEVATION_DEG = 80;

/** A camera place about a body: scene units, and degrees in scene axes. */
export interface SystemView {
	distance: number;
	latitude: number;
	longitude: number;
}

const DEG = Math.PI / 180;

/** The unit normal of an orbit's plane in scene axes, along its angular momentum. */
export function orbitNormal(i: number, om: number): Vec3 {
	// Ecliptic (sin i sin Ω, −sin i cos Ω, cos i), in the scene's (x, z, −y).
	return [
		Math.sin(i * DEG) * Math.sin(om * DEG),
		Math.cos(i * DEG),
		Math.sin(i * DEG) * Math.cos(om * DEG)
	];
}

/**
 * The camera's direction from the target: `elevationDeg` above the plane of
 * `normal`, toward the barycentre seen from `host` (scene units), and on the
 * barycentre's side of the plane. A plane face-on to the barycentre turns
 * toward the scene's +x.
 */
export function frameDirection(
	host: Readonly<Vec3>,
	normal: Readonly<Vec3>,
	elevationDeg: number
): Vec3 {
	const len = Math.hypot(host[0], host[1], host[2]);
	const s: Vec3 = len > 0 ? [-host[0] / len, -host[1] / len, -host[2] / len] : [1, 0, 0];
	const along = s[0] * normal[0] + s[1] * normal[1] + s[2] * normal[2];
	const sign = along < 0 ? -1 : 1;
	let p: Vec3 = [s[0] - along * normal[0], s[1] - along * normal[1], s[2] - along * normal[2]];
	let plen = Math.hypot(p[0], p[1], p[2]);
	if (plen < 1e-9) {
		const x = normal[0];
		p = [1 - x * normal[0], -x * normal[1], -x * normal[2]];
		plen = Math.hypot(p[0], p[1], p[2]);
		if (plen < 1e-9) {
			p = [0, 0, 1];
			plen = 1;
		}
	}
	const c = Math.cos(elevationDeg * DEG);
	const h = Math.sin(elevationDeg * DEG) * sign;
	return [
		(c * p[0]) / plen + h * normal[0],
		(c * p[1]) / plen + h * normal[1],
		(c * p[2]) / plen + h * normal[2]
	];
}

/** The view of `host` from above the plane of `normal`, `distance` away. */
export function planeView(
	host: Readonly<Vec3>,
	normal: Readonly<Vec3>,
	distance: number
): SystemView {
	return viewAlong(frameDirection(host, normal, FRAME_ELEVATION_DEG), distance);
}

/**
 * The view of `host` from `POLE_ELEVATION_DEG` above the plane of `normal`,
 * on the barycentre's side, `distance` away. It leans off the pole toward the
 * scene's horizontal, so it is at least `90° − POLE_ELEVATION_DEG` from the
 * scene's up whatever the plane's tilt.
 */
export function poleView(
	host: Readonly<Vec3>,
	normal: Readonly<Vec3>,
	distance: number
): SystemView {
	const side = host[0] * normal[0] + host[1] * normal[1] + host[2] * normal[2] > 0 ? -1 : 1;
	const n: Vec3 = [side * normal[0], side * normal[1], side * normal[2]];
	const k = n[1] < 0 ? -1 : 1;
	let p: Vec3 = [k * n[1] * n[0], k * (n[1] * n[1] - 1), k * n[1] * n[2]];
	let plen = Math.hypot(p[0], p[1], p[2]);
	if (plen < 1e-9) {
		p = [1, 0, 0];
		plen = 1;
	}
	const c = Math.cos(POLE_ELEVATION_DEG * DEG) / plen;
	const h = Math.sin(POLE_ELEVATION_DEG * DEG);
	return viewAlong([c * p[0] + h * n[0], c * p[1] + h * n[1], c * p[2] + h * n[2]], distance);
}

function viewAlong(d: Readonly<Vec3>, distance: number): SystemView {
	const { latitude, longitude } = cartesianToSpherical([d[0], d[1], d[2]], [0, 0, 0]);
	return { distance, latitude, longitude };
}

/** The view of a link to a system whose outer orbit is `outerAU`, the target
 *  in the system (its host or one of its planets). */
export function systemView(
	host: Readonly<Vec3>,
	normal: Readonly<Vec3>,
	outerAU: number
): SystemView {
	return planeView(host, normal, FRAME_OUTER_ORBITS * outerAU * AU_SCALE);
}
