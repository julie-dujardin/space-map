/**
 * Camera paths for a recording, in scene units. A pose is where the eye is,
 * what it looks at and which way is up, all relative to one body's centre so
 * that a close view keeps its precision while that body moves.
 */

import type { Vec3 } from '#lib/scene/animation/math.ts';

export interface ScenePose {
	/** The body the vectors are measured from. */
	ref: string;
	eye: Vec3;
	look: Vec3;
	up: Vec3;
}

export const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const length = (a: Vec3): number => Math.hypot(a[0], a[1], a[2]);
export const normalize = (a: Vec3): Vec3 => scale(a, 1 / (length(a) || 1));
export const cross = (a: Vec3, b: Vec3): Vec3 => [
	a[1] * b[2] - a[2] * b[1],
	a[2] * b[0] - a[0] * b[2],
	a[0] * b[1] - a[1] * b[0]
];
export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;
export const lerpVec = (a: Vec3, b: Vec3, t: number): Vec3 => [
	lerp(a[0], b[0], t),
	lerp(a[1], b[1], t),
	lerp(a[2], b[2], t)
];
/** Distances span twenty orders of magnitude, so they blend by ratio. */
export const lerpLog = (a: number, b: number, t: number): number => a * Math.pow(b / a, t);

/** Slow in and out, with no jolt at either end. */
export function ease(t: number): number {
	const c = Math.min(Math.max(t, 0), 1);
	return c * c * c * (c * (6 * c - 15) + 10);
}

/** Slow in and out, gentler at the ends than {@link ease}. */
export function smoothstep(t: number): number {
	const c = Math.min(Math.max(t, 0), 1);
	return c * c * (3 - 2 * c);
}

/** From 0 to 1 on a cubic whose slopes at the ends are 1 - `ein` and
 *  1 - `eout`: 0 runs on at an even pace, 1 eases to rest. */
export function paced(t: number, [ein, eout]: [number, number]): number {
	const c = Math.min(Math.max(t, 0), 1);
	return c * c * (3 - 2 * c) + c * (1 - c) * ((1 - c) * (1 - ein) - c * (1 - eout));
}

/** `v` turned by the least rotation that takes unit `from` to unit `to`. */
export function carry(v: Vec3, from: Vec3, to: Vec3): Vec3 {
	const axis = cross(from, to);
	const sin = length(axis);
	const cos = dot(from, to);
	if (sin < 1e-9) return v;
	const k = scale(axis, 1 / sin);
	return add(add(scale(v, cos), scale(cross(k, v), sin)), scale(k, dot(k, v) * (1 - cos)));
}

/** Spherical blend of two unit vectors. */
export function slerp(a: Vec3, b: Vec3, t: number): Vec3 {
	const cos = Math.min(Math.max(dot(a, b), -1), 1);
	const angle = Math.acos(cos);
	if (angle < 1e-9) return normalize(lerpVec(a, b, t));
	// Opposite vectors have no plane of their own: turn through any perpendicular.
	if (Math.PI - angle < 1e-6) {
		const side = normalize(cross(a, Math.abs(a[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0]));
		const half = t * Math.PI;
		return add(scale(a, Math.cos(half)), scale(side, Math.sin(half)));
	}
	const s = Math.sin(angle);
	return add(scale(a, Math.sin((1 - t) * angle) / s), scale(b, Math.sin(t * angle) / s));
}

/**
 * The zoom-and-pan path of van Wijk and Nuij (2003): the way between two views
 * of different size that looks shortest to the eye. It pulls out until both
 * ends fit, crosses, and goes in again. `w` is the width in view, `u` the
 * distance along the line between the centres. `rho` sets how far it pulls out.
 */
export function zoomPath(
	w0: number,
	w1: number,
	distance: number,
	rho = Math.SQRT2
): { span: number; at: (s: number) => { u: number; w: number } } {
	const r2 = rho * rho;
	if (distance < 1e-9 * Math.max(w0, w1)) {
		const k = Math.log(w1 / w0);
		return {
			span: Math.abs(k) / rho,
			at: (s) => ({ u: 0, w: w0 * Math.exp(Math.sign(k) * rho * s) })
		};
	}
	const b = (w: number, sign: number) =>
		(w1 * w1 - w0 * w0 + sign * r2 * r2 * distance * distance) / (2 * w * r2 * distance);
	// ln(-b + sqrt(b² + 1)) is -asinh(b), which stays exact when b is large.
	const r0 = -Math.asinh(b(w0, 1));
	const r1 = -Math.asinh(b(w1, -1));
	const span = (r1 - r0) / rho;
	return {
		span,
		at: (s) => ({
			u: (w0 / r2) * (Math.cosh(r0) * Math.tanh(rho * s + r0) - Math.sinh(r0)),
			w: (w0 * Math.cosh(r0)) / Math.cosh(rho * s + r0)
		})
	};
}

/** A pose in absolute scene units, for blending poses on two bodies. */
export interface WorldPose {
	eye: Vec3;
	look: Vec3;
	up: Vec3;
}

/**
 * The pose a fraction `t` of the way along the zoom path from `a` to `b`. The
 * view's width is the eye's distance to what it looks at. Equal steps of `t`
 * look like equal steps of motion, and the view turns evenly over them.
 */
export function travelPose(a: WorldPose, b: WorldPose, t: number, rho?: number): WorldPose {
	const da = sub(a.look, a.eye);
	const db = sub(b.look, b.eye);
	const w0 = length(da);
	const w1 = length(db);
	const across = sub(b.look, a.look);
	const distance = length(across);
	const path = zoomPath(w0, w1, distance, rho);
	const { u, w } = path.at(t * path.span);
	const look = distance > 0 ? add(a.look, scale(across, u / distance)) : a.look;
	const dir = slerp(normalize(da), normalize(db), t);
	return {
		eye: sub(look, scale(dir, w)),
		look,
		up: slerp(normalize(a.up), normalize(b.up), t)
	};
}

/**
 * A smooth curve through `points` ([x, y], x rising) that never overshoots
 * between two of them (Fritsch and Carlson): a height keyed above the ground
 * stays above it, and a date keyed forward never runs back. Past either end
 * it goes on straight at the slope it ends with, so that a slope read across
 * an end still sees the curve move.
 */
export function monotone(points: readonly (readonly [number, number])[]): (x: number) => number {
	const n = points.length;
	const xs = points.map((p) => p[0]);
	const ys = points.map((p) => p[1]);
	if (n === 1) return () => ys[0];
	const d: number[] = [];
	for (let i = 0; i < n - 1; i++) d.push((ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]));
	const m: number[] = [d[0]];
	for (let i = 1; i < n - 1; i++) m.push(d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2);
	m.push(d[n - 2]);
	for (let i = 0; i < n - 1; i++) {
		if (d[i] === 0) {
			m[i] = m[i + 1] = 0;
			continue;
		}
		const a = m[i] / d[i];
		const b = m[i + 1] / d[i];
		const s = a * a + b * b;
		if (s > 9) {
			const k = 3 / Math.sqrt(s);
			m[i] = k * a * d[i];
			m[i + 1] = k * b * d[i];
		}
	}
	return (x) => {
		if (x <= xs[0]) return ys[0] + m[0] * (x - xs[0]);
		if (x >= xs[n - 1]) return ys[n - 1] + m[n - 1] * (x - xs[n - 1]);
		let i = 0;
		while (x > xs[i + 1]) i++;
		const h = xs[i + 1] - xs[i];
		const t = (x - xs[i]) / h;
		const t2 = t * t;
		const t3 = t2 * t;
		return (
			(2 * t3 - 3 * t2 + 1) * ys[i] +
			(t3 - 2 * t2 + t) * h * m[i] +
			(-2 * t3 + 3 * t2) * ys[i + 1] +
			(t3 - t2) * h * m[i + 1]
		);
	};
}

/**
 * A smooth curve through points in space, each at its own time. Its shape is
 * a centripetal Catmull-Rom curve, which keeps close to the points and never
 * loops or cusps between them however unevenly they are spaced; its pace is a
 * {@link monotone} curve from time to place along it, so the camera never
 * comes back. Past either end it goes on straight at the speed it ends with.
 */
export function spline(points: readonly (readonly [number, Vec3])[]): (x: number) => Vec3 {
	const n = points.length;
	const ps = points.map((p) => p[1]);
	if (n < 2) return () => ps[0];
	// Ghost points past each end, in line with the last step.
	const all = [sub(scale(ps[0], 2), ps[1]), ...ps, sub(scale(ps[n - 1], 2), ps[n - 2])];
	const knots = [0];
	for (let i = 1; i < all.length; i++) {
		knots.push(knots[i - 1] + Math.max(Math.sqrt(length(sub(all[i], all[i - 1]))), 1e-12));
	}
	// Knots of the real points, 1..n in `all`.
	const pace = monotone(points.map(([x], i) => [x, knots[i + 1]] as const));
	const at = (tau: number): Vec3 => {
		let i = 1;
		while (i < n - 1 && tau > knots[i + 1]) i++;
		const [t0, t1, t2, t3] = [knots[i - 1], knots[i], knots[i + 1], knots[i + 2]];
		const [p0, p1, p2, p3] = [all[i - 1], all[i], all[i + 1], all[i + 2]];
		const mix = (a: Vec3, b: Vec3, ta: number, tb: number) => lerpVec(a, b, (tau - ta) / (tb - ta));
		const a1 = mix(p0, p1, t0, t1);
		const a2 = mix(p1, p2, t1, t2);
		const a3 = mix(p2, p3, t2, t3);
		const b1 = mix(a1, a2, t0, t2);
		const b2 = mix(a2, a3, t1, t3);
		return mix(b1, b2, t1, t2);
	};
	const x0 = points[0][0];
	const x1 = points[n - 1][0];
	const h = (x1 - x0) * 1e-4;
	return (x) => {
		if (x < x0) {
			const v = scale(sub(at(pace(x0 + h)), ps[0]), 1 / h);
			return add(ps[0], scale(v, x - x0));
		}
		if (x > x1) {
			const v = scale(sub(ps[n - 1], at(pace(x1 - h))), 1 / h);
			return add(ps[n - 1], scale(v, x - x1));
		}
		return at(pace(x));
	};
}
