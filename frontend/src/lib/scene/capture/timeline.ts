/**
 * A whole tour as one shot: legs of camera motion that run into each other
 * without stopping.
 */

import type { Move } from './scenario';
import type { Sky } from './sky';
import { add, cross, dot, length, normalize, scale, sub, type ScenePose } from './path';
import type { Vec3 } from '#lib/scene/animation/math.ts';

export interface Leg {
	name: string;
	seconds: number;
	/** Called with the fraction of the leg, from 0 to 1. */
	move: Move;
	/** The most seconds each side of this leg's start that the seam with the
	 *  leg before may take: a leg that meets the one before at its pace
	 *  needs little, and keeps what is near the seam. */
	seam?: number;
}

export interface Chain {
	seconds: number;
	/** The pose at `x` seconds into the tour. */
	pose(x: number, sky: Sky): ScenePose;
	/** The leg at `x` seconds, for the logs. */
	legAt(x: number): string;
	/** When the leg named `name` starts, in seconds. */
	startOf(name: string): number;
}

/** A pose as what moves smoothly: the eye, the way it looks, how far off
 *  what it looks at is (by ratio), and its top. */
interface Parts {
	eye: Vec3;
	dir: Vec3;
	logSpan: number;
	up: Vec3;
}

function parts(pose: ScenePose, origin: Vec3, sky: Sky): Parts {
	const c = sub(sky.centre(pose.ref), origin);
	const d = sub(pose.look, pose.eye);
	return {
		eye: add(c, pose.eye),
		dir: normalize(d),
		logSpan: Math.log(length(d)),
		up: normalize(pose.up)
	};
}

/** Cubic Hermite through two values and their rates over `L` seconds. */
function hermite(p0: number, m0: number, p1: number, m1: number, tau: number, L: number) {
	const t2 = tau * tau;
	const t3 = t2 * tau;
	return (
		(2 * t3 - 3 * t2 + 1) * p0 +
		(t3 - 2 * t2 + tau) * L * m0 +
		(-2 * t3 + 3 * t2) * p1 +
		(t3 - t2) * L * m1
	);
}

function hermiteVec(p0: Vec3, m0: Vec3, p1: Vec3, m1: Vec3, tau: number, L: number): Vec3 {
	return [0, 1, 2].map((k) => hermite(p0[k], m0[k], p1[k], m1[k], tau, L)) as Vec3;
}

/**
 * Legs one after another. Within `overlap` seconds of each seam the pose
 * runs on a cubic from where the ending leg is, at its speed, to where the
 * starting one is, at its: the camera keeps its pace through the seam
 * whatever the two legs do past their own ends.
 */
export function chain(legs: Leg[], overlap = 2): Chain {
	const starts: number[] = [];
	let at = 0;
	for (const leg of legs) {
		starts.push(at);
		at += leg.seconds;
	}
	const index = (x: number): number => {
		let i = legs.length - 1;
		while (i > 0 && starts[i] > x) i--;
		return i;
	};
	const local = (i: number, x: number, sky: Sky) =>
		legs[i].move(Math.min(Math.max((x - starts[i]) / legs[i].seconds, 0), 1), sky);
	// One frame: finer steps pick up the noise of places read at AU scales.
	const h = 1 / 60;
	// The most each side of seam `i` a blend may take, within half of either leg.
	const widest = (i: number) =>
		Math.min(legs[i].seam ?? overlap / 2, legs[i - 1].seconds / 2, legs[i].seconds / 2);
	// What each seam takes, set when the tour first comes near it.
	const halves: number[] = [];
	const half = (i: number, sky: Sky): number => (halves[i] ??= fit(i, sky));
	const near = (i: number, x: number, sky: Sky) =>
		Math.abs(x - starts[i]) < widest(i) && Math.abs(x - starts[i]) < half(i, sky);

	/** The widest half-blend over which a cubic can carry both legs' rates
	 *  without overshooting: a move that grows by orders of magnitude a
	 *  second gets a short one. */
	function fit(i: number, sky: Sky): number {
		let w = widest(i);
		for (let k = 0; k < 6; k++) {
			const a = starts[i] - w;
			const b = starts[i] + w;
			const origin = sky.centre(local(i, b, sky).ref);
			const e = (j: number, x: number) => parts(local(j, x, sky), origin, sky).eye;
			const p0 = e(i - 1, a);
			const p1 = e(i, b);
			const delta = sub(p1, p0);
			const d2 = dot(delta, delta);
			const r = (m: Vec3) => (d2 > 0 ? (2 * w * dot(m, delta)) / d2 : 0);
			const alpha = r(scale(sub(p0, e(i - 1, a - h)), 1 / h));
			const beta = r(scale(sub(e(i, b + h), p1), 1 / h));
			if (Math.max(alpha, beta) <= 3) break;
			w *= 0.6;
		}
		return w;
	}

	function seam(i: number, x: number, sky: Sky): ScenePose {
		const w = half(i, sky);
		const a = starts[i] - w;
		const b = starts[i] + w;
		const L = b - a;
		const tau = (x - a) / L;
		const A = local(i - 1, a, sky);
		const B = local(i, b, sky);
		const ref = tau < 0.5 ? A.ref : B.ref;
		const origin = sky.centre(ref);
		const p0 = parts(A, origin, sky);
		const p1 = parts(B, origin, sky);
		// Rates from inside each leg, with the sky held: how the camera moves
		// against the bodies, which is what the blend must carry on.
		const q0 = parts(local(i - 1, a - h, sky), origin, sky);
		const q1 = parts(local(i, b + h, sky), origin, sky);
		const rate = (p: Vec3, q: Vec3, sign: number) => scale(sub(p, q), sign / h);
		let m0 = rate(p0.eye, q0.eye, 1);
		let m1 = rate(q1.eye, p1.eye, 1);
		// Each end's rate kept within three times the chord, along it: inside
		// that box a cubic never overshoots and comes back (Fritsch and
		// Carlson), and an end within it keeps its own rate.
		const delta = sub(p1.eye, p0.eye);
		const d2 = dot(delta, delta);
		if (d2 > 0) {
			const within = (m: Vec3): Vec3 => {
				const r = (L * dot(m, delta)) / d2;
				return r > 3 ? scale(m, 3 / r) : m;
			};
			m0 = within(m0);
			m1 = within(m1);
		}
		const eye = hermiteVec(p0.eye, m0, p1.eye, m1, tau, L);
		const dir = normalize(
			hermiteVec(p0.dir, rate(p0.dir, q0.dir, 1), p1.dir, rate(q1.dir, p1.dir, 1), tau, L)
		);
		const span = Math.exp(
			hermite(
				p0.logSpan,
				(p0.logSpan - q0.logSpan) / h,
				p1.logSpan,
				(q1.logSpan - p1.logSpan) / h,
				tau,
				L
			)
		);
		const rawUp = hermiteVec(p0.up, rate(p0.up, q0.up, 1), p1.up, rate(q1.up, p1.up, 1), tau, L);
		const up = normalize(cross(cross(dir, rawUp), dir));
		return { ref, eye, look: add(eye, scale(dir, span)), up };
	}

	return {
		seconds: at,
		legAt: (x) => legs[index(x)].name,
		startOf: (name) => starts[legs.findIndex((l) => l.name === name)],
		pose(x, sky) {
			const i = index(x);
			if (i > 0 && near(i, x, sky)) return seam(i, x, sky);
			if (i < legs.length - 1 && near(i + 1, x, sky)) return seam(i + 1, x, sky);
			return local(i, x, sky);
		}
	};
}
