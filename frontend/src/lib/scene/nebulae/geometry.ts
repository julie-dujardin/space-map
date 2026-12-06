/**
 * The Gaussian of a nebula on the sky, as the sprites and the picking read it:
 * the catalogue's ellipse at two sigma, the major axis at its position angle,
 * and a depth of the minor semi-axis.
 */

import type { Vec3 } from '#lib/scene/dust/octahedral.ts';

/** The axes of a nebula's ellipsoid, each the unit axis times its sigma, pc. */
export interface NebulaAxes {
	a: Vec3;
	b: Vec3;
	c: Vec3;
}

/** A semi-axis of the catalogue is two sigma of the Gaussian. */
export const SIGMA_PER_SEMI_AXIS = 0.5;

/**
 * The Gaussian of a nebula at `at` (tree axes, pc from the barycentre), from
 * its semi-axes on the sky (pc) and the position angle of the major one (deg,
 * east of north), as the Sun sees it. With no angle it is a circle of their
 * geometric mean. Null with no size.
 */
export function nebulaAxes(
	at: Vec3,
	major: number,
	minor: number,
	angleDeg: number
): NebulaAxes | null {
	if (!(major > 0)) return null;
	const other = minor > 0 ? minor : major;
	const sky = skyAxes(at);
	if (!sky) return null;
	const { east, north, away } = sky;
	const known = Number.isFinite(angleDeg);
	const round = Math.sqrt(major * other);
	const [sMajor, sMinor] = known ? [major, other] : [round, round];
	const angle = known ? (angleDeg * Math.PI) / 180 : 0;
	const [c, s] = [Math.cos(angle), Math.sin(angle)];
	const along = (u: number, v: number, sigma: number): Vec3 => [
		(u * north[0] + v * east[0]) * sigma,
		(u * north[1] + v * east[1]) * sigma,
		(u * north[2] + v * east[2]) * sigma
	];
	const depth = Math.min(sMajor, sMinor) * SIGMA_PER_SEMI_AXIS;
	return {
		a: along(c, s, sMajor * SIGMA_PER_SEMI_AXIS),
		b: along(-s, c, sMinor * SIGMA_PER_SEMI_AXIS),
		c: [away[0] * depth, away[1] * depth, away[2] * depth]
	};
}

/** The unit axes east, north and away from the Sun at `at` (tree axes, pc
 *  from the barycentre), right-handed in that order. Null at the origin. */
export function skyAxes(at: Vec3): { east: Vec3; north: Vec3; away: Vec3 } | null {
	const r = Math.hypot(at[0], at[1], at[2]);
	if (r === 0) return null;
	const [x, y, z] = [at[0] / r, at[1] / r, at[2] / r];
	const flat = Math.hypot(x, y);
	const [ca, sa] = flat > 0 ? [x / flat, y / flat] : [1, 0];
	return { east: [-sa, ca, 0], north: [-z * ca, -z * sa, flat], away: [x, y, z] };
}

/** A 2×2 symmetric matrix: xx, xy, yy. */
export type Covariance = [number, number, number];

/**
 * The covariance of a Gaussian at `v` (view axes, the camera looking down −z)
 * on the view plane, z = −1, from its axes on view axes: the projection's
 * derivative at the centre, as the glow's sprites take it (`regions.ts`).
 */
export function planeCovariance(v: Vec3, axes: readonly Vec3[]): Covariance {
	const iz = 1 / -v[2];
	const ux = v[0] * iz;
	const uy = v[1] * iz;
	let xx = 0;
	let xy = 0;
	let yy = 0;
	for (const a of axes) {
		const px = (a[0] + ux * a[2]) * iz;
		const py = (a[1] + uy * a[2]) * iz;
		xx += px * px;
		xy += px * py;
		yy += py * py;
	}
	return [xx, xy, yy];
}

/** The variances along the axes of a covariance, larger first. */
export function principal([xx, xy, yy]: Covariance): [number, number] {
	const mean = (xx + yy) / 2;
	const spread = Math.sqrt(((xx - yy) / 2) ** 2 + xy * xy);
	return [mean + spread, Math.max(mean - spread, 0)];
}

/** Whether (dx, dy) from the centre is inside `k` sigma of the covariance.
 *  A degenerate one holds no point. */
export function insideEllipse(
	[xx, xy, yy]: Covariance,
	dx: number,
	dy: number,
	k: number
): boolean {
	const det = xx * yy - xy * xy;
	if (!(det > 0)) return false;
	return (yy * dx * dx - 2 * xy * dx * dy + xx * dy * dy) / det <= k * k;
}
