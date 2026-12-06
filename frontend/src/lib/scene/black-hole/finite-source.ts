/**
 * Where a static observer sees a point source at a finite distance from a
 * Schwarzschild black hole: the reference for the lens on a companion star.
 *
 * Lengths are in Schwarzschild radii. The observer is at `r` and the source
 * at `R` from the hole's centre, with `R` far over 1. `beta` is the angle
 * from the hole's centre to the source as the observer sees it with no lens,
 * `theta` the angle to an image of it: the primary on the source's side of
 * the hole, the secondary on the other.
 *
 * A view ray at `theta` leaves on a straight line that passes the hole at its
 * impact parameter `b = r · sin θ / √(1 − 1/r)`, turned by `bend(θ)`. At the
 * radius `R` it is at the angle `θ − bend(θ) + asin(b / R)` about the hole,
 * from the point opposite the observer. The source is there at
 * `χ = β + asin(r · sin β / R)`, so for the primary
 *
 *   θ − bend(θ) + asin(b(θ) / R) = β + asin(r · sin β / R)
 *
 * and for the secondary the same with `−χ` on the right. With small angles
 * and `bend = 2 / b` this is the point lens with
 * `θE² = 2 · D_ls / (D_l · D_s)`. The line is the ray's own to `b / (2R²)` rad.
 */
import { shadowAngle, traceRay } from './geodesic.ts';

/** The observer's distance to a source at `R` that it sees at `beta` with no lens. */
export function sourceRange(r: number, R: number, beta: number): number {
	return r * Math.cos(beta) + Math.sqrt(R * R - (r * Math.sin(beta)) ** 2);
}

/** `theta` of an image of a source at `R` from the hole and at `beta` (0 to
 *  π) from its centre, for a static observer at `r < R`. */
export function finiteImage(
	r: number,
	R: number,
	beta: number,
	image: 'primary' | 'secondary' = 'primary'
): number {
	const edge = shadowAngle(r);
	const k = Math.sqrt(1 - 1 / r);
	const chi = beta + Math.asin(Math.min((r * Math.sin(beta)) / R, 1));
	const target = image === 'primary' ? chi : -chi;
	const residual = (theta: number): number => {
		const ray = traceRay(r, theta);
		if (ray.captured) return -Infinity;
		const b = (r * Math.sin(theta)) / k;
		return theta - ray.bend + Math.asin(Math.min(b / R, 1)) - target;
	};
	// theta = edge + exp(s): the bend is near linear in s at the shadow's edge.
	let lo = Math.log(Math.PI - edge) - 40;
	let hi = Math.log(Math.PI - edge);
	for (let i = 0; i < 200 && hi - lo > 1e-14; i++) {
		const mid = 0.5 * (lo + hi);
		if (residual(edge + Math.exp(mid)) < 0) lo = mid;
		else hi = mid;
	}
	return edge + Math.exp(0.5 * (lo + hi));
}
