/**
 * Checks that measure what a viewer sees. The oracle's I2 works on projected
 * points and stretches without bound beside the camera, off screen. These
 * measure a chord's error as an angle seen from the camera, in pixels at the
 * screen centre, and only for points inside the view.
 */

import { sceneToKm, type Truth } from './oracle';
import type { ProbeTrail } from './probe-trail-harness';
import type { Camera } from './world';
import type { Vec3 } from './synthetic';

export interface Seen {
	px: number;
	km: number;
	/** Newer and older date of the segment. */
	t0: number;
	t1: number;
	what: string;
}

const sub = (a: Readonly<Vec3>, b: Readonly<Vec3>): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a: Readonly<Vec3>, b: Readonly<Vec3>) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: Readonly<Vec3>, b: Readonly<Vec3>): Vec3 => [
	a[1] * b[2] - a[2] * b[1],
	a[2] * b[0] - a[0] * b[2],
	a[0] * b[1] - a[1] * b[0]
];
const unit = (a: Readonly<Vec3>): Vec3 => {
	const l = Math.hypot(...a);
	return [a[0] / l, a[1] / l, a[2] / l];
};

function pointSegment(p: Readonly<Vec3>, a: Readonly<Vec3>, b: Readonly<Vec3>): number {
	const ab = sub(b, a);
	const l2 = dot(ab, ab);
	const u = l2 > 0 ? Math.max(0, Math.min(1, dot(sub(p, a), ab) / l2)) : 0;
	return Math.hypot(p[0] - a[0] - u * ab[0], p[1] - a[1] - u * ab[1], p[2] - a[2] - u * ab[2]);
}

/** A view of the trail frame from `cam`, which must stand around the frame body. */
export function viewOf(cam: Camera) {
	const f = unit(sub(cam.target, cam.eye));
	let r = cross(f, [0, 1, 0]);
	if (Math.hypot(...r) < 1e-9) r = cross(f, [1, 0, 0]);
	r = unit(r);
	const u = cross(r, f);
	const F = cam.heightPx / 2 / Math.tan((cam.fovDeg * Math.PI) / 360);
	const halfH = cam.heightPx / 2;
	const halfW = (halfH * 16) / 9;
	/** Inside a 16:9 view. */
	const inView = (p: Readonly<Vec3>): boolean => {
		const d = sub(p, cam.eye);
		const z = dot(d, f);
		if (!(z > 0)) return false;
		return Math.abs((dot(d, r) / z) * F) <= halfW && Math.abs((dot(d, u) / z) * F) <= halfH;
	};
	/** Pixels at the screen centre that a length `d` at `p` covers. */
	const px = (d: number, p: Readonly<Vec3>): number => (d / Math.hypot(...sub(p, cam.eye))) * F;
	return { inView, px };
}

/**
 * I2 as seen: for every drawn segment, `n` truth points inside its span that
 * are in view lie within `tolPx` of the segment, and `n` points of the
 * segment in view lie within `tolPx` of the truth polyline over the span.
 */
export function seenChords(
	trail: ProbeTrail,
	truth: Truth,
	cam: Camera,
	tolPx = 1,
	n = 24
): Seen[] {
	const view = viewOf(cam);
	const out: Seen[] = [];
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (trail.breaks.includes(i)) continue;
		const a = trail.verts[i];
		const b = trail.verts[i + 1];
		if (a.model || b.model) continue;
		const pts: Vec3[] = [];
		let gap = false;
		for (let k = 0; k <= n; k++) {
			const p = truth(b.jd + ((a.jd - b.jd) * k) / n);
			if (!p) {
				gap = true;
				break;
			}
			pts.push(p);
		}
		if (gap) {
			if (view.inView(a.pos) || view.inView(b.pos)) {
				out.push({ px: Infinity, km: Infinity, t0: a.jd, t1: b.jd, what: 'spans a gap' });
			}
			continue;
		}
		let worst = 0;
		let km = 0;
		let what = '';
		for (let k = 1; k < n; k++) {
			const p = pts[k];
			if (!view.inView(p)) continue;
			const d = pointSegment(p, a.pos, b.pos);
			const px = view.px(d, p);
			if (px > worst) [worst, km, what] = [px, sceneToKm(d), 'path off the chord'];
		}
		for (let k = 1; k < n; k++) {
			const w = k / n;
			const q: Vec3 = [0, 1, 2].map((j) => b.pos[j] + (a.pos[j] - b.pos[j]) * w) as Vec3;
			if (!view.inView(q)) continue;
			let best = Infinity;
			for (let j = 0; j < n; j++) best = Math.min(best, pointSegment(q, pts[j], pts[j + 1]));
			const px = view.px(best, q);
			if (px > worst) [worst, km, what] = [px, sceneToKm(best), 'chord off the path'];
		}
		if (worst > tolPx) out.push({ px: worst, km, t0: a.jd, t1: b.jd, what });
	}
	return out;
}

/** I1 as seen: every vertex in view lies within `tolPx` of the truth at its date. */
export function seenVerts(trail: ProbeTrail, truth: Truth, cam: Camera, tolPx = 0.5): Seen[] {
	const view = viewOf(cam);
	const out: Seen[] = [];
	for (let i = 1; i < trail.verts.length; i++) {
		const v = trail.verts[i];
		if (v.model || !view.inView(v.pos)) continue;
		const t = truth(v.jd);
		if (!t) {
			out.push({ px: Infinity, km: Infinity, t0: v.jd, t1: v.jd, what: 'vertex with no data' });
			continue;
		}
		const d = Math.hypot(...sub(v.pos, t));
		const px = view.px(d, t);
		if (px > tolPx)
			out.push({ px, km: sceneToKm(d), t0: v.jd, t1: v.jd, what: 'vertex off the path' });
	}
	return out;
}

export function worstSeen(vs: Seen[]): Seen | null {
	let w: Seen | null = null;
	for (const v of vs) if (!w || v.px > w.px) w = v;
	return w;
}

export function saySeen(v: Seen | null): string {
	if (!v) return 'ok';
	const px = Number.isFinite(v.px) ? `${v.px.toFixed(2)} px` : 'inf px';
	const km = Number.isFinite(v.km) ? `${v.km.toFixed(3)} km` : '';
	return `${v.what} jd ${v.t0.toFixed(5)}..${v.t1.toFixed(5)} ${px} ${km}`.trim();
}
