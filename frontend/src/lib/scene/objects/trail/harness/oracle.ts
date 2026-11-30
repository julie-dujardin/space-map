/**
 * Invariant checks for probe trails (PLAN.md §5). The truth is the ephemeris:
 * the production propagator on the record whose resolved primary is the drawn
 * frame, over the chunks the store holds. Distances are judged in screen
 * pixels for a fixed camera.
 */

import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import {
	findSubChunkIndex,
	jdToEt,
	probePositionScene
} from '#lib/fetch/position/probes/propagate.ts';
import {
	PROBE_METHOD_CHEBYSHEV,
	PROBE_METHOD_KEPLER_DRIFT,
	PROBE_METHOD_KEPLER_PURE
} from '#lib/fetch/position/format.ts';
import type { Probe } from '#lib/fetch/position/probes/parse.ts';
import { EDGE_MARGIN_S } from '#lib/fetch/position/probes/trail.ts';
import { resolveProbePrimary } from '#lib/fetch/position/probes/primary.ts';
import { lagrangeSampleTransform } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { AU_KM, AU_SCALE, kmToScene } from '#lib/math/units.ts';
import type { ProbeTrail, TrailVertex } from './probe-trail-harness';
import type { Camera, TrailWorld } from './world';
import type { Vec3 } from './synthetic';

export type Truth = (jd: number) => Vec3 | null;

export interface Violation {
	inv: string;
	/** Date of the newer and older end of the segment, or the vertex date twice. */
	t0: number;
	t1: number;
	px: number;
	km: number;
	note?: string;
}

export const sceneToKm = (s: number): number => (s / AU_SCALE) * AU_KM;

/** Chunks covering `t` per zone: every chunk the data has, held or not. */
function* chunksAt(world: TrailWorld, t: number) {
	for (const [zone, params] of world.data.params) {
		const chunk = world.data.chunk(zone, chunkIndexForJd(params, t));
		if (chunk) yield { params, chunk };
	}
}

/** A craft carried by another over `[fromJd, toJd)`: there its ephemeris is
 *  the carrier's, where it has no record of its own. */
export interface TruthRide {
	carrierId: string;
	fromJd: number;
	toJd: number;
}

/** A fit that places the craft at `jd` with GM `mu`: a Kepler fit with no
 *  mean motion holds it still, which no craft does. */
function moves(probe: Probe, jd: number, mu: number): boolean {
	const i = findSubChunkIndex(probe, jdToEt(jd));
	if (i < 0) return false;
	const sub = probe.subChunks[i];
	if (sub.method === PROBE_METHOD_CHEBYSHEV) return true;
	if (sub.method === PROBE_METHOD_KEPLER_DRIFT) return sub.nMeanRadS > 0;
	if (sub.method === PROBE_METHOD_KEPLER_PURE) return mu > 0 && sub.aKm > 0;
	return false;
}

/** The ephemeris of `probeId` in `frameKey`, from every chunk of the data,
 *  where a fit places it. A Lagrange trail is drawn co-rotating as of
 *  `lagrangeJd`, by `share` of the Sun–Earth line's turn since each date. */
export function truthInFrame(
	world: TrailWorld,
	probeId: string,
	frameKey: string,
	lagrangeJd?: number,
	ride?: TruthRide,
	share = 1
): Truth {
	const turn = lagrangeJd !== undefined ? lagrangeSampleTransform(lagrangeJd, share) : null;
	const v = new Float64Array(3);
	const find = (id: string, t: number): Vec3 | null => {
		for (const { params, chunk } of chunksAt(world, t)) {
			for (const probe of chunk.probes) {
				if (probe.id !== id) continue;
				const primary = resolveProbePrimary(
					probe,
					t,
					params.fit_center_naif_id,
					null,
					(id) => id === frameKey
				);
				if (!primary || primary.id !== frameKey) continue;
				if (!moves(probe, t, primary.muKm3S2)) continue;
				const p = probePositionScene(probe, t, primary.muKm3S2);
				if (p) return p;
			}
		}
		return null;
	};
	return (t) => {
		let p = find(probeId, t);
		if (!p && ride && t >= ride.fromJd && t < ride.toJd) p = find(ride.carrierId, t);
		if (!p || !turn) return p;
		v[0] = p[0];
		v[1] = p[1];
		v[2] = p[2];
		turn(t, v);
		return [v[0], v[1], v[2]];
	};
}

/** Projects a point of the trail frame to pixels. Null behind the camera.
 *  `angPx` is the pixel size of a distance `d` seen at point `p`, for any `p`. */
export type Projector = ((p: Readonly<Vec3>) => [number, number] | null) & {
	heightPx: number;
	angPx: (d: number, p: Readonly<Vec3>) => number;
};

/** Pinhole projection. `offset` moves points of the trail frame into the
 *  frame of the camera's body. */
export function projector(cam: Camera, offset: Readonly<Vec3> = [0, 0, 0]): Projector {
	const f = norm(subV(cam.target, cam.eye));
	let r = cross(f, [0, 1, 0]);
	if (Math.hypot(...r) < 1e-9) r = cross(f, [1, 0, 0]);
	r = norm(r);
	const u = cross(r, f);
	const F = cam.heightPx / 2 / Math.tan((cam.fovDeg * Math.PI) / 360);
	const project = (p: Readonly<Vec3>): [number, number] | null => {
		const d: Vec3 = [
			p[0] + offset[0] - cam.eye[0],
			p[1] + offset[1] - cam.eye[1],
			p[2] + offset[2] - cam.eye[2]
		];
		const z = dot(d, f);
		if (!(z > 1e-12)) return null;
		return [(dot(d, r) / z) * F, (dot(d, u) / z) * F];
	};
	const eye = subV(cam.eye, offset);
	const angPx = (d: number, p: Readonly<Vec3>): number => (d / Math.hypot(...subV(p, eye))) * F;
	return Object.assign(project, { heightPx: cam.heightPx, angPx });
}

function pointSegment2(p: [number, number], a: [number, number], b: [number, number]): number {
	const abx = b[0] - a[0];
	const aby = b[1] - a[1];
	const len2 = abx * abx + aby * aby;
	const u =
		len2 > 0 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * abx + (p[1] - a[1]) * aby) / len2)) : 0;
	return Math.hypot(p[0] - a[0] - u * abx, p[1] - a[1] - u * aby);
}

function pointSegment3(p: Readonly<Vec3>, a: Readonly<Vec3>, b: Readonly<Vec3>): number {
	const ab = subV(b, a);
	const len2 = dot(ab, ab);
	const u = len2 > 0 ? Math.max(0, Math.min(1, dot(subV(p, a), ab) / len2)) : 0;
	return Math.hypot(p[0] - a[0] - u * ab[0], p[1] - a[1] - u * ab[1], p[2] - a[2] - u * ab[2]);
}

function isBreak(trail: ProbeTrail, i: number): boolean {
	return trail.breaks.includes(i);
}

/** Turns about its frame centre a trail may make and still be held to the
 *  camera's coarser tolerance. One orbit is one turn. */
export const MAX_COARSE_TURNS = 2;

/** Turns the drawn trail makes about its frame centre. */
export function turns(trail: ProbeTrail): number {
	let angle = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (isBreak(trail, i)) continue;
		const a = trail.verts[i].pos;
		const b = trail.verts[i + 1].pos;
		const cx = a[1] * b[2] - a[2] * b[1];
		const cy = a[2] * b[0] - a[0] * b[2];
		const cz = a[0] * b[1] - a[1] * b[0];
		angle += Math.atan2(Math.hypot(cx, cy, cz), a[0] * b[0] + a[1] * b[1] + a[2] * b[2]);
	}
	return angle / (2 * Math.PI);
}

/** Half extent of the region checked on screen, in pixels: the view and a
 *  margin around it. Far off screen, the projection's stretch near the image
 *  plane turns metres into thousands of pixels nobody sees. */
function shownPx(proj: Projector): number {
	return proj.heightPx;
}

function onScreen(p: [number, number], half: number): boolean {
	return Math.abs(p[0]) <= half && Math.abs(p[1]) <= half;
}

/** The segment from `a` to `b` may cross the checked region. */
function crossesScreen(a: [number, number], b: [number, number], half: number): boolean {
	return (
		Math.max(a[0], b[0]) >= -half &&
		Math.min(a[0], b[0]) <= half &&
		Math.max(a[1], b[1]) >= -half &&
		Math.min(a[1], b[1]) <= half
	);
}

/** Stated error bound of an extrapolated (model) piece: this share of the
 *  trail's drawn length. The conic does not hold the Sun's own motion about
 *  the barycentre, which the data shows at about 1.5e-3 of the length. */
export const MODEL_TOL_SHARE = 2e-3;

function angleOf(p: Readonly<Vec3>, q: Readonly<Vec3>): number {
	return Math.atan2(Math.hypot(...cross(p, q)), p[0] * q[0] + p[1] * q[1] + p[2] * q[2]);
}

/** Largest angle one step of {@link revolutionDays} turns through, rad. */
const REVOLUTION_STEP = 0.02;
/** Shortest step of {@link revolutionDays}, days: edges of the data are found
 *  to this. */
const MIN_STEP_DAYS = 0.05 / 86400;
/** Longest step of {@link revolutionDays} over data, days. */
const DATA_STEP_DAYS = 0.25;
/** Longest step over a stretch with no data, days: a leg of data shorter
 *  than this between two holes can be stepped over. */
const HOLE_STEP_DAYS = 1 / 48;
/** Share of the cap a leg past a hole is read over, the least angle whose
 *  shape is read, and below it the most an orbit's distance changes per
 *  radian, in log: the trail's own rule for telling an orbit from an open
 *  path ({@link legIsOrbit}). */
const LEG_SHARE = 1 / 4;
const LEG_MIN_FIT = Math.PI / 16;
const LEG_MAX_SPREAD = 8;

/**
 * Walk the truth back from `t` (which has data) in steps of at most
 * {@link REVOLUTION_STEP}, calling `turn(angle, tNew, tOld, rOld)` per step
 * that sweeps. A jump in the data (a move that stays as large when halved)
 * sweeps nothing. Stops at `lo`, at the first date with no data (found to
 * {@link MIN_STEP_DAYS}), or when `turn` returns true; returns where it got
 * and, at a hole, the date found with no data.
 */
function sweepBack(
	truth: Truth,
	t: number,
	lo: number,
	stops: readonly number[],
	turn: (angle: number, tNew: number, tOld: number, r: number) => boolean
): { t: number; hole: number } {
	let next = 0;
	let p = truth(t)!;
	let h = 60 / 86400;
	while (t > lo) {
		while (next < stops.length && stops[next] >= t) next++;
		const tn = Math.max(lo, t - h, next < stops.length ? stops[next] : -Infinity);
		const q = truth(tn);
		if (!q) {
			if (t - tn > MIN_STEP_DAYS) {
				h = (t - tn) / 2;
				continue;
			}
			return { t, hole: tn };
		}
		const a = angleOf(p, q);
		if (a > REVOLUTION_STEP && t - tn > MIN_STEP_DAYS) {
			h = (t - tn) / 2;
			continue;
		}
		// Still that far in a twentieth of a second: a jump in the data, which
		// the trail leaves a gap at, when one half of the step holds all of the
		// move; else fast motion past the centre, which it draws.
		let jump = false;
		if (a > REVOLUTION_STEP) {
			const m = truth((t + tn) / 2);
			const move = Math.hypot(...subV(q, p));
			jump = !m || Math.max(Math.hypot(...subV(m, p)), Math.hypot(...subV(q, m))) > 0.9 * move;
		}
		if (!jump && turn(a, t, tn, Math.hypot(...q))) return { t: tn, hole: NaN };
		p = q;
		t = tn;
		if (a < REVOLUTION_STEP / 4) h = Math.min(2 * h, DATA_STEP_DAYS);
	}
	return { t, hole: NaN };
}

/** Newest date in `(lo, hi)` with data, where `lo` has data and `hi` none. */
function dataEdge(truth: Truth, lo: number, hi: number): number {
	while (hi - lo > MIN_STEP_DAYS) {
		const mid = (lo + hi) / 2;
		if (truth(mid)) lo = mid;
		else hi = mid;
	}
	return lo;
}

/**
 * The leg of data back from `t` to the next date with none, read over
 * `days` at most, is an orbit: it sweeps a full turn, or the orbit equation
 * 1/r = A + B cos θ + C sin θ (θ the angle swept) fits it with e < 1.
 */
function legIsOrbit(truth: Truth, t: number, days: number): boolean {
	const TURN = 2 * Math.PI;
	const m = new Float64Array(9);
	const v = new Float64Array(3);
	let swept = 0;
	let n = 0;
	let rMin = Infinity;
	let rMax = 0;
	let scale = NaN;
	const add = (theta: number, r: number) => {
		if (!(r > 0)) return;
		if (Number.isNaN(scale)) scale = r;
		const b = [1, Math.cos(theta), Math.sin(theta)];
		for (let i = 0; i < 3; i++) {
			v[i] += (b[i] * scale) / r;
			for (let j = 0; j < 3; j++) m[3 * i + j] += b[i] * b[j];
		}
		n++;
		rMin = Math.min(rMin, r);
		rMax = Math.max(rMax, r);
	};
	add(0, Math.hypot(...truth(t)!));
	sweepBack(truth, t, t - days, [], (a, _tn, _to, r) => {
		swept += a;
		add(swept, r);
		return swept >= TURN;
	});
	if (swept >= TURN) return true;
	const spread = n > 0 ? Math.log(rMax / rMin) : 0;
	if (n < 5 || swept < LEG_MIN_FIT) return spread <= LEG_MAX_SPREAD * swept;
	const [A, B, C] = solve3(m, v);
	return A > 0 && B * B + C * C < A * A;
}

function solve3(m: Float64Array, v: Float64Array): [number, number, number] {
	const [a, b, c, d, e, f, g, h, i] = m;
	const det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g);
	if (!(Math.abs(det) > 0)) return [NaN, NaN, NaN];
	const [p, q, r] = v;
	return [
		(p * (e * i - f * h) - b * (q * i - f * r) + c * (q * h - e * r)) / det,
		(a * (q * i - f * r) - p * (d * i - f * g) + c * (d * r - q * g)) / det,
		(a * (e * r - q * h) - b * (d * r - q * g) + p * (d * h - e * g)) / det
	];
}

/**
 * The span a closed orbit's trail should have at `jd`: days back over which
 * the truth sweeps one full turn about the frame centre, read densely
 * (steps of at most {@link REVOLUTION_STEP}, no fit structure). A jump in the
 * data (a move that stays as large when halved) sweeps nothing. `also` adds
 * dates to read at, such as the drawn vertices: a spike in the data narrower
 * than a step would hide between two reads. `capDays` and `closed: false`
 * where it does not close within that.
 *
 * Across a date with no data the angle is unknown. The sum goes on across it
 * into a leg that is an orbit by its own shape ({@link legIsOrbit}, read over
 * a quarter of the cap from the hole, past the cap if need be), so a seam in
 * an orbit is no second loop; an open leg ends the span at the hole, so two
 * flybys are never one trail. A leg's shape is read on `legTruth`: for a
 * trail swept co-rotating, the inertial path, as the trail reads it.
 */
export function revolutionDays(
	truth: Truth,
	jd: number,
	capDays: number,
	also: readonly number[] = [],
	legTruth: Truth = truth
): { days: number; closed: boolean } {
	const TURN = 2 * Math.PI;
	const lo = jd - capDays;
	const stops = [...also].filter((x) => x < jd && x > lo).sort((a, b) => b - a);
	let need = TURN;
	let t = jd;
	let hole = truth(t) ? NaN : t;
	let closedAt = NaN;
	for (;;) {
		if (Number.isNaN(hole)) {
			const got = sweepBack(truth, t, lo, stops, (a, tNew, tOld) => {
				if (a < need) {
					need -= a;
					return false;
				}
				closedAt = tNew - ((tNew - tOld) * need) / a;
				return true;
			});
			if (!Number.isNaN(closedAt)) return { days: jd - closedAt, closed: true };
			if (Number.isNaN(got.hole)) break;
			hole = got.hole;
		}
		// Over the hole to the newest date of the next leg.
		let h = MIN_STEP_DAYS;
		let tn = hole - h;
		while (tn > lo && !truth(tn)) {
			hole = tn;
			h = Math.min(2 * h, HOLE_STEP_DAYS);
			tn = hole - h;
		}
		if (!(tn > lo)) break;
		t = dataEdge(truth, tn, hole);
		hole = NaN;
		if (!legIsOrbit(legTruth, t, capDays * LEG_SHARE)) return { days: jd - t, closed: false };
	}
	return { days: capDays, closed: false };
}

/** Drawn length of a trail, km. */
export function trailLengthKm(trail: ProbeTrail): number {
	let len = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (!isBreak(trail, i)) len += Math.hypot(...subV(trail.verts[i].pos, trail.verts[i + 1].pos));
	}
	return sceneToKm(len);
}

/** Error allowed on a model vertex or segment, km. */
function modelTolKm(trail: ProbeTrail): number {
	return MODEL_TOL_SHARE * trailLengthKm(trail);
}

/** I1: every vertex but the head lies on the ephemeris at its date. A vertex
 *  is checked when it or its truth is on screen. A model vertex is held to
 *  {@link MODEL_TOL_SHARE} of the trail length where the data has a place. */
export function checkOnPath(
	trail: ProbeTrail,
	truth: Truth,
	proj: Projector,
	tolPx = 0.5
): Violation[] {
	const out: Violation[] = [];
	const half = shownPx(proj);
	const modelKm = modelTolKm(trail);
	for (let i = 1; i < trail.verts.length; i++) {
		const v = trail.verts[i];
		const t = truth(v.jd);
		// A model vertex over a date with no data has nothing to be held to.
		if (!t && v.model) continue;
		if (!t) {
			out.push({ inv: 'I1', t0: v.jd, t1: v.jd, px: Infinity, km: Infinity, note: 'no data' });
			continue;
		}
		const d = Math.hypot(...subV(v.pos, t));
		const km = sceneToKm(d);
		if (v.model) {
			if (km > modelKm) {
				const note = `model piece, bound ${modelKm.toFixed(0)} km`;
				out.push({ inv: 'I1', t0: v.jd, t1: v.jd, px: proj.angPx(d, t), km, note });
			}
			continue;
		}
		const a = proj(v.pos);
		const b = proj(t);
		if (!(a && onScreen(a, half)) && !(b && onScreen(b, half))) continue;
		const px = a && b ? Math.hypot(a[0] - b[0], a[1] - b[1]) : proj.angPx(d, t);
		if (px > tolPx) out.push({ inv: 'I1', t0: v.jd, t1: v.jd, px, km });
	}
	return out;
}

/** I2: `n` ephemeris points inside each drawn segment's time span stay within
 *  `tolPx` of the segment, and every point of the segment stays within `tolPx`
 *  of the ephemeris over that span. The second test catches a segment drawn
 *  across a jump in the data. A segment over a date with no data is a
 *  violation. A segment is checked when it or its truth crosses the screen; one
 *  with an end behind the camera is measured by angle. A segment with a model
 *  end is held to {@link MODEL_TOL_SHARE} of the trail length where the data
 *  covers its span.
 *
 *  `tolPx` grows with the camera's tolerance scale only (a coarser base still
 *  refines to the camera's tolerance), and only for a trail that winds at most
 *  {@link MAX_COARSE_TURNS} times about its frame centre: a coarser camera
 *  tolerance is for a long arc, and a trail of many loops spans more than one
 *  orbit, which it would hide. */
export function checkChords(
	trail: ProbeTrail,
	truth: Truth,
	proj: Projector,
	tolPx = 1,
	n = 16
): Violation[] {
	const out: Violation[] = [];
	if (trail.viewScale > 1) {
		const k = turns(trail);
		if (k <= MAX_COARSE_TURNS) tolPx *= trail.viewScale;
		else {
			const note = `${k.toFixed(1)} turns at view scale ${trail.viewScale}`;
			const t1 = trail.verts[trail.verts.length - 1].jd;
			out.push({ inv: 'I2', t0: trail.verts[0].jd, t1, px: Infinity, km: Infinity, note });
		}
	}
	const half = shownPx(proj);
	const modelKm = modelTolKm(trail);
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (isBreak(trail, i)) continue;
		const a = trail.verts[i];
		const b = trail.verts[i + 1];
		const pts: Vec3[] = [];
		let gap = false;
		for (let k = 1; k <= n; k++) {
			const p = truth(b.jd + ((a.jd - b.jd) * k) / (n + 1));
			if (!p) {
				gap = true;
				break;
			}
			pts.push(p);
		}
		const pa = proj(a.pos);
		const pb = proj(b.pos);
		const truthShown = pts.some((p) => {
			const q = proj(p);
			return q !== null && onScreen(q, half);
		});
		const drawnShown = pa && pb ? crossesScreen(pa, pb, half) : pa !== null || pb !== null;
		if (!a.model && !b.model && !drawnShown && !truthShown) continue;
		if (gap && (a.model || b.model)) continue;
		if (gap) {
			out.push({ inv: 'I2', t0: a.jd, t1: b.jd, px: Infinity, km: Infinity, note: 'spans a gap' });
			continue;
		}
		if (a.model || b.model) {
			const v = modelChord(a, b, pts, truth, modelKm, proj);
			if (v) out.push(v);
			continue;
		}
		let worstPx = 0;
		let worstKm = 0;
		for (const p of pts) {
			const pp = proj(p);
			const d = pointSegment3(p, a.pos, b.pos);
			let px: number;
			if (pa && pb && pp) px = pointSegment2(pp, pa, pb);
			else if (pp && onScreen(pp, half)) px = proj.angPx(d, p);
			else continue;
			if (px > worstPx) {
				worstPx = px;
				worstKm = sceneToKm(d);
			}
		}
		if (worstPx > tolPx) {
			out.push({ inv: 'I2', t0: a.jd, t1: b.jd, px: worstPx, km: worstKm });
			continue;
		}
		const far =
			pa && pb
				? segmentOffPath(a, b, pa, pb, truth, proj, tolPx)
				: segmentOffPathByAngle(a, b, truth, proj, tolPx);
		if (far) out.push(far);
	}
	return out;
}

/** A segment with a model end, in km: the truth within `tolKm` of it and it
 *  within `tolKm` of the truth over its span. A chord may also err by the
 *  trail's sampling tolerance, 2⁻¹¹ of its distance from the frame body. */
function modelChord(
	a: TrailVertex,
	b: TrailVertex,
	pts: Vec3[],
	truth: Truth,
	tolKm: number,
	proj: Projector
): Violation | null {
	let worst = 0;
	let at: Vec3 = a.pos;
	for (const p of pts) {
		const d = pointSegment3(p, a.pos, b.pos);
		if (d > worst) [worst, at] = [d, p];
	}
	const dense: Vec3[] = [];
	for (let k = 0; k <= 256; k++) {
		const p = truth(b.jd + ((a.jd - b.jd) * k) / 256);
		if (p) dense.push(p);
	}
	// The two-sided test needs the data over the whole span.
	for (let k = 1; k < 64 && dense.length === 257; k++) {
		const u = k / 64;
		const q: Vec3 = [0, 1, 2].map((j) => b.pos[j] + (a.pos[j] - b.pos[j]) * u) as Vec3;
		let best = Infinity;
		for (const p of dense) best = Math.min(best, Math.hypot(...subV(p, q)));
		if (best > worst) [worst, at] = [best, q];
	}
	const km = sceneToKm(worst);
	const bound = tolKm + sceneToKm(2 ** -11 * Math.max(Math.hypot(...a.pos), Math.hypot(...b.pos)));
	if (km <= bound) return null;
	const note = `model piece, bound ${bound.toFixed(0)} km`;
	return { inv: 'I2', t0: a.jd, t1: b.jd, px: proj.angPx(worst, at), km, note };
}

/** {@link segmentOffPath} for a segment with an end behind the camera: the
 *  points of the segment on screen, by angle. */
function segmentOffPathByAngle(
	a: TrailVertex,
	b: TrailVertex,
	truth: Truth,
	proj: Projector,
	tolPx: number
): Violation | null {
	const half = shownPx(proj);
	const dense: Vec3[] = [];
	for (let k = 0; k <= 512; k++) {
		const p = truth(b.jd + ((a.jd - b.jd) * k) / 512);
		if (p) dense.push(p);
	}
	let worstPx = 0;
	for (let k = 1; k < 256; k++) {
		const u = k / 256;
		const q: Vec3 = [0, 1, 2].map((j) => b.pos[j] + (a.pos[j] - b.pos[j]) * u) as Vec3;
		const pq = proj(q);
		if (!pq || !onScreen(pq, half)) continue;
		let best = Infinity;
		for (const p of dense) best = Math.min(best, Math.hypot(...subV(p, q)));
		worstPx = Math.max(worstPx, proj.angPx(best, q));
	}
	if (worstPx <= tolPx) return null;
	const km = sceneToKm(Math.hypot(...subV(a.pos, b.pos)));
	return { inv: 'I2', t0: a.jd, t1: b.jd, px: worstPx, km, note: 'not flown (behind camera)' };
}

/** The point of segment `a`–`b` farthest from the ephemeris over its span,
 *  when it is more than `tolPx` away. Null for a segment the probe flew. */
function segmentOffPath(
	a: { jd: number; pos: Vec3 },
	b: { jd: number; pos: Vec3 },
	pa: [number, number],
	pb: [number, number],
	truth: Truth,
	proj: Projector,
	tolPx: number
): Violation | null {
	const lenPx = Math.hypot(pa[0] - pb[0], pa[1] - pb[1]);
	if (lenPx <= 2 * tolPx) return null;
	const m = Math.min(2048, Math.ceil((4 * lenPx) / tolPx));
	const pts: [number, number][] = [];
	for (let k = 0; k <= m; k++) {
		const p = truth(b.jd + ((a.jd - b.jd) * k) / m);
		const pp = p && proj(p);
		if (pp) pts.push(pp);
	}
	const steps = Math.min(256, Math.ceil(lenPx / tolPx));
	let worstPx = 0;
	for (let k = 1; k < steps; k++) {
		const u = k / steps;
		const q: [number, number] = [pb[0] + (pa[0] - pb[0]) * u, pb[1] + (pa[1] - pb[1]) * u];
		let best = Infinity;
		for (const p of pts) best = Math.min(best, Math.hypot(p[0] - q[0], p[1] - q[1]));
		worstPx = Math.max(worstPx, best);
	}
	if (worstPx <= tolPx) return null;
	const km = sceneToKm(Math.hypot(...subV(a.pos, b.pos)));
	return { inv: 'I2', t0: a.jd, t1: b.jd, px: worstPx, km, note: 'not flown (data jump)' };
}

export interface Sphere {
	id: string;
	/** Centre relative to the trail's frame centre, scene units. */
	center: Vec3;
	radiusKm: number;
}

/** I3: no drawn segment passes inside a body unless the probe's path does. */
export function checkCrossings(
	trail: ProbeTrail,
	truth: Truth,
	bodies: Sphere[],
	n = 64
): Violation[] {
	const out: Violation[] = [];
	for (const s of bodies) {
		const R = kmToScene(s.radiusKm);
		for (let i = 0; i + 1 < trail.verts.length; i++) {
			if (isBreak(trail, i)) continue;
			const a = trail.verts[i];
			const b = trail.verts[i + 1];
			const d = pointSegment3(s.center, a.pos, b.pos);
			if (d >= R * (1 - 1e-6)) continue;
			let pathMin = Infinity;
			for (let k = 0; k <= n + 1; k++) {
				const p = truth(b.jd + ((a.jd - b.jd) * k) / (n + 1));
				if (p) pathMin = Math.min(pathMin, Math.hypot(...subV(p, s.center)));
			}
			if (pathMin < R) continue;
			out.push({
				inv: 'I3',
				t0: a.jd,
				t1: b.jd,
				px: NaN,
				km: sceneToKm(R - d),
				note: `${s.id}: ${(d / R).toFixed(3)} R from centre`
			});
		}
	}
	return out;
}

/** Time spans of the drawn segments of `trail`, UTC JD. */
function drawnSpans(trail: ProbeTrail): [number, number][] {
	const spans: [number, number][] = [];
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (isBreak(trail, i)) continue;
		const a = trail.verts[i].jd;
		const b = trail.verts[i + 1].jd;
		spans.push([Math.min(a, b), Math.max(a, b)]);
	}
	return spans;
}

/** Checks that a chunk that arrives or leaves takes no date off the trail
 *  inside its window. Every date that `before` drew inside
 *  `[after.jd − spanDays, after.jd]` is drawn by `after` too. The oldest
 *  `slack` of the span is not checked, as in {@link checkCoverage}. */
export function checkNoShrink(
	before: ProbeTrail,
	after: ProbeTrail,
	spanDays: number,
	n = 512,
	slack = 0.02
): Violation[] {
	if (before.frameKey !== after.frameKey) return [];
	const was = drawnSpans(before);
	const now = drawnSpans(after);
	const lo = after.jd - spanDays * (1 - slack);
	let lost = 0;
	let first = NaN;
	const step = spanDays / n;
	for (let k = 1; k < n; k++) {
		const t = after.jd - k * step;
		if (t < lo) break;
		if (!was.some(([a, b]) => t > a && t < b)) continue;
		if (now.some(([a, b]) => t >= a && t <= b)) continue;
		lost++;
		if (Number.isNaN(first)) first = t;
	}
	if (lost === 0) return [];
	return [
		{
			inv: 'I5',
			t0: first,
			t1: lo,
			px: NaN,
			km: NaN,
			note: `${(lost * step).toFixed(3)} d drawn before a chunk came or went, not after`
		}
	];
}

/** How much faster than the clock a trail's oldest end may move forward
 *  between two frames: where a rule hands over (an escape, leaving the
 *  Lagrange envelope) it takes a few grid steps to. */
export const POP_RATE = 12;
/** And by how much more, as a share of the span and in days. */
export const POP_SPAN_SHARE = 0.01;
export const POP_DAYS = 0.005;
/** How much faster than the clock the oldest end of a trail part way into a
 *  Lagrange one may move over a frame, however smoothly: its two reaches
 *  blend with the date (the Lagrange one rising at most ~10× the clock, the
 *  blend's own drift ~9×), so a faster end follows one of them closing. */
export const HANDOVER_RATE = 24;

/** Vertices up to the oldest one on a drawn segment: one past a break draws
 *  nothing. */
export function drawnTo(t: ProbeTrail): number {
	let n = t.verts.length;
	while (n >= 2 && t.breaks.includes(n - 2)) n--;
	return n;
}

/**
 * No pop: from frame `before` to frame `after` (forward play), the oldest end
 * of the drawn trail (a vertex past a break draws nothing) moves forward over
 * data by at most `rate` ({@link POP_RATE}) times the clock's step, plus
 * {@link POP_SPAN_SHARE} of the span and {@link POP_DAYS}: the end is the
 * place on the path at the window's start, which moves with the date. It
 * may step back (a trail that grows, a hole leaving the window). A frame
 * switch is not checked. A stretch with no data, which `hasData` tells
 * (sampled densely), does not count: the trail may end at a hole, so its end
 * may jump across one, but not over the data either side of it.
 */
export function checkPop(
	before: ProbeTrail,
	after: ProbeTrail,
	hasData: (jd: number) => boolean,
	rate = POP_RATE
): Violation | null {
	const n0 = drawnTo(before);
	const n1 = drawnTo(after);
	if (before.frameKey !== after.frameKey || n0 < 2 || n1 < 2) return null;
	const was = before.verts[n0 - 1].jd;
	const now = after.verts[n1 - 1].jd;
	const dt = after.jd - before.jd;
	const span = before.jd - was;
	const allowed = rate * Math.max(dt, 0) + POP_SPAN_SHARE * span + POP_DAYS;
	if (!(now - was > allowed)) return null;
	const n = Math.min(20_000, Math.max(256, Math.ceil((now - was) / 0.005)));
	let withData = 0;
	for (let k = 0; k < n; k++) if (hasData(was + ((now - was) * (k + 0.5)) / n)) withData++;
	const moved = ((now - was) * withData) / n;
	if (!(moved > allowed)) return null;
	return {
		inv: 'pop',
		t0: now,
		t1: was,
		px: NaN,
		km: NaN,
		note: `oldest end ${(now - was).toFixed(3)} d forward (${moved.toFixed(3)} d of it over data) in ${(dt * 86400).toFixed(1)} s (allowed ${allowed.toFixed(3)} d), ${span.toFixed(3)} → ${(after.jd - now).toFixed(3)} d drawn`
	};
}

/** Most the drawn frame of a trail may turn between two frames, rad per day
 *  of clock: the Sun–Earth line's rate, the Lagrange handover's blend over
 *  its ramp (≤ 3.5 rad of age over 22.5 d), and a margin. */
export const MOVE_RATE = 0.25;
/** What two samplings of one path may differ by, as a share of the distance
 *  from the frame centre: a few base tolerances. */
export const MOVE_SHARE = 2 ** -9;

/**
 * The whole-trail move invariant between two frames of forward or backward
 * play in one frame: every drawn vertex of `before` whose date `after` still
 * draws lies within {@link MOVE_RATE} times the clock's step (as a turn about
 * the frame centre) plus {@link MOVE_SHARE} of its distance from the centre,
 * of the segments `after` draws near that date. The distance counts as no
 * less than `floor` (scene units), the frame body's radius, under which the
 * trail's tolerance does not get finer. A pop of the frame the trail
 * is drawn in moves the whole trail with its old end where it was, which
 * {@link checkPop} cannot see.
 */
export function checkMove(before: ProbeTrail, after: ProbeTrail, floor = 0): Violation | null {
	if (before.frameKey !== after.frameKey || after.verts.length < 2) return null;
	const dt = Math.abs(after.jd - before.jd);
	const oldest = after.verts[drawnTo(after) - 1]?.jd ?? Infinity;
	const span = Math.max(before.jd - oldest, 0);
	const near = Math.max(2, 0.05 * span);
	let worst: { v: TrailVertex; d: number; allowed: number } | null = null;
	for (let i = 1; i < before.verts.length; i++) {
		const v = before.verts[i];
		if (v.model || v.jd < oldest || v.jd > Math.min(before.jd, after.jd)) continue;
		const last = i === before.verts.length - 1;
		const drawn = !before.breaks.includes(i - 1) || (!last && !before.breaks.includes(i));
		if (!drawn) continue;
		const r = Math.max(Math.hypot(...v.pos), floor);
		const allowed = r * (MOVE_RATE * dt + MOVE_SHARE);
		let d = Infinity;
		for (let k = 0; k + 1 < after.verts.length && d > allowed; k++) {
			if (after.breaks.includes(k)) continue;
			const a = after.verts[k];
			const b = after.verts[k + 1];
			if (Math.min(a.jd, b.jd) > v.jd + near || Math.max(a.jd, b.jd) < v.jd - near) continue;
			d = Math.min(d, pointSegment3(v.pos, a.pos, b.pos));
		}
		if (d === Infinity || d <= allowed) continue;
		if (!worst || d / allowed > worst.d / worst.allowed) worst = { v, d, allowed };
	}
	if (!worst) return null;
	const { v, d, allowed } = worst;
	return {
		inv: 'move',
		t0: v.jd,
		t1: v.jd,
		px: NaN,
		km: sceneToKm(d),
		note: `vertex of ${(before.jd - v.jd).toFixed(2)} d back moved ${Math.round(sceneToKm(d)).toLocaleString('en')} km (${(d / Math.hypot(...v.pos)).toFixed(4)} of its distance) in ${(dt * 86400).toFixed(1)} s (allowed ${Math.round(sceneToKm(allowed)).toLocaleString('en')} km)`
	};
}

/** How far a written alpha may lie off the ramp the drawn line asks for:
 *  float32 rounding, and the drawing's slow turn between rewrites. */
export const FADE_TOL = 0.005;

/**
 * The fade follows the line as drawn on every frame: the full-trail alpha of
 * each drawn vertex falls linearly with the length along the drawn line from
 * the head, to 0 at the tip, a segment into a gap's end adding none:
 * alpha_k = alpha_head · (1 − A_k / A_end). The head and the tip move
 * between rewrites, so a ramp spread only at a rewrite saws as they do, and
 * one spread over another frame's layout (a trail part way into a Lagrange
 * one, laid out in the frame of its flag) jumps where the flag flips while
 * its drawing does not move.
 */
export function checkFade(trail: ProbeTrail): Violation | null {
	const ramp = trail.ramp;
	if (!ramp) return null;
	const p = ramp.findIndex((v) => !v.hidden);
	if (p < 0) return null;
	const along = [0];
	for (let k = p + 1; k < ramp.length; k++) {
		const a = ramp[k - 1].pos;
		const b = ramp[k].pos;
		const step = ramp[k].hidden ? 0 : Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
		along.push(along[along.length - 1] + step);
	}
	const end = along[along.length - 1];
	if (!(end > 0)) return null;
	const top = ramp[p].alpha;
	let worst: { k: number; got: number; want: number } | null = null;
	for (let k = p + 1; k < ramp.length; k++) {
		if (ramp[k].hidden) continue;
		const want = top * (1 - along[k - p] / end);
		const got = ramp[k].alpha;
		if (Math.abs(got - want) <= FADE_TOL) continue;
		if (!worst || Math.abs(got - want) > Math.abs(worst.got - worst.want)) worst = { k, got, want };
	}
	if (!worst) return null;
	const v = ramp[worst.k];
	return {
		inv: 'fade',
		t0: v.jd,
		t1: v.jd,
		px: NaN,
		km: NaN,
		note: `alpha ${worst.got.toFixed(4)} of a vertex ${(trail.jd - v.jd).toFixed(2)} d back, the drawn line asks ${worst.want.toFixed(4)} (head side ${top.toFixed(4)})`
	};
}

/** Largest change of the full-trail alpha at a date both frames draw:
 *  `after`'s ramp read at each date of `before`'s. */
export function fadeJump(before: ProbeTrail, after: ProbeTrail): { d: number; jd: number } {
	const a = before.ramp ?? [];
	const b = (after.ramp ?? []).filter((v) => !v.hidden);
	let out = { d: 0, jd: NaN };
	// Both newest first.
	let k = 0;
	for (const v of a) {
		if (v.hidden) continue;
		while (k + 1 < b.length && b[k + 1].jd > v.jd) k++;
		if (k + 1 >= b.length) break;
		const [n, o] = [b[k], b[k + 1]];
		if (!(n.jd >= v.jd && v.jd >= o.jd) || n.jd === o.jd) continue;
		const u = (n.jd - v.jd) / (n.jd - o.jd);
		const d = Math.abs(n.alpha + u * (o.alpha - n.alpha) - v.alpha);
		if (d > out.d) out = { d, jd: v.jd };
	}
	return out;
}

/** {@link EDGE_MARGIN_S} in days, with room for rounding. */
const EDGE_DAYS = (2 * EDGE_MARGIN_S) / 86400;

/** I5: every date in `[jd − spanDays, jd]` where the export has data in the
 *  frame lies under a drawn segment, once the store has settled. The oldest
 *  `slack` of the span is not checked: the trail and the oracle read the
 *  period from slightly different states. A segment's end within
 *  {@link EDGE_MARGIN_S} of a data edge counts as on it: the trail samples an
 *  edge that far inside. Reports the uncovered days. */
export function checkCoverage(
	trail: ProbeTrail,
	truth: Truth,
	spanDays: number,
	n = 512,
	slack = 0.02
): Violation[] {
	const jd = trail.jd;
	const spans = drawnSpans(trail);
	let missed = 0;
	let first = NaN;
	const step = spanDays / n;
	for (let k = 1; k < n * (1 - slack); k++) {
		const t = jd - k * step;
		if (!truth(t)) continue;
		if (spans.some(([lo, hi]) => t >= lo - EDGE_DAYS && t <= hi + EDGE_DAYS)) continue;
		missed++;
		if (Number.isNaN(first)) first = t;
	}
	if (missed === 0) return [];
	return [
		{
			inv: 'I5',
			t0: first,
			t1: jd - spanDays,
			px: NaN,
			km: NaN,
			note: `${(missed * step).toFixed(3)} of ${spanDays.toFixed(3)} d with data not drawn`
		}
	];
}

/** I4: the head is the rendered body, on the ephemeris of the drawn frame. */
export function checkHead(
	trail: ProbeTrail,
	truth: Truth,
	proj: Projector,
	tolPx = 0.5
): Violation[] {
	const out: Violation[] = [];
	const head = trail.verts[0];
	if (!head || !trail.body) return out;
	const a = proj(head.pos);
	const b = proj(trail.body);
	if (a && b && Math.hypot(a[0] - b[0], a[1] - b[1]) > tolPx) {
		out.push({
			inv: 'I4',
			t0: head.jd,
			t1: head.jd,
			px: Math.hypot(a[0] - b[0], a[1] - b[1]),
			km: sceneToKm(Math.hypot(...subV(head.pos, trail.body))),
			note: 'head is not the body'
		});
	}
	const t = truth(head.jd);
	const c = t && proj(t);
	if (!t) {
		out.push({
			inv: 'I4',
			t0: head.jd,
			t1: head.jd,
			px: Infinity,
			km: Infinity,
			note: 'no frame data at head'
		});
	} else if (a && c && Math.hypot(a[0] - c[0], a[1] - c[1]) > tolPx) {
		out.push({
			inv: 'I4',
			t0: head.jd,
			t1: head.jd,
			px: Math.hypot(a[0] - c[0], a[1] - c[1]),
			km: sceneToKm(Math.hypot(...subV(head.pos, t))),
			note: 'head off the frame ephemeris'
		});
	}
	return out;
}

/** Largest distance in pixels from a vertex of one polyline to the other,
 *  over the vertices in the checked region. */
export function polylineGapPx(a: ProbeTrail, b: ProbeTrail, proj: Projector): number {
	const one = (x: ProbeTrail, y: ProbeTrail): number => {
		const ys = y.verts.map((v) => proj(v.pos));
		let worst = 0;
		for (const v of x.verts) {
			const p = proj(v.pos);
			if (!p || !onScreen(p, shownPx(proj))) continue;
			let best = Infinity;
			for (let i = 0; i + 1 < ys.length; i++) {
				const s0 = ys[i];
				const s1 = ys[i + 1];
				if (!s0 || !s1 || y.breaks.includes(i)) continue;
				best = Math.min(best, pointSegment2(p, s0, s1));
			}
			if (ys.length === 1 && ys[0]) best = Math.hypot(p[0] - ys[0][0], p[1] - ys[0][1]);
			if (best > worst) worst = best;
		}
		return worst;
	};
	return Math.max(one(a, b), one(b, a));
}

/** float32 rounding of a written vertex, as a share of its distance from
 *  the basis it was written against, with a margin. */
const FLOAT32_ROUND = 2 ** -22;

/** I6: identical vertex dates, and positions equal to the float32 rounding of
 *  each vertex against its own write basis. */
export function sameTrail(a: ProbeTrail, b: ProbeTrail): boolean {
	if (a.verts.length !== b.verts.length) return false;
	if (a.breaks.join() !== b.breaks.join()) return false;
	for (let i = 0; i < a.verts.length; i++) {
		const p = a.verts[i];
		const q = b.verts[i];
		if (p.jd !== q.jd || Boolean(p.model) !== Boolean(q.model)) return false;
		const tol = FLOAT32_ROUND * ((p.w ?? 0) + (q.w ?? 0)) + 1e-15;
		if (Math.hypot(...subV(p.pos, q.pos)) > tol) return false;
	}
	return true;
}

/** Bodies with a radius, centred relative to the trail frame at the frame date. */
export function spheresAround(world: TrailWorld, frameKey: string): Sphere[] {
	const origin = world.placed(frameKey);
	if (!origin) return [];
	const out: Sphere[] = [];
	for (const [id, f] of world.fixed) {
		if (!(f.radiusKm > 0)) continue;
		const p = world.placed(id);
		if (p) out.push({ id, center: subV(p, origin), radiusKm: f.radiusKm });
	}
	return out;
}

/** Offset from the trail frame centre to the camera's body. */
export function cameraOffset(world: TrailWorld, frameKey: string): Vec3 {
	const origin = world.placed(frameKey);
	const cam = world.placed(world.camera.around);
	return origin && cam ? subV(origin, cam) : [0, 0, 0];
}

/** Ranks by pixels, then by kilometres for checks with no pixel measure. */
function score(v: Violation): number {
	if (Number.isFinite(v.px)) return v.px;
	if (!Number.isNaN(v.px)) return Infinity;
	return Number.isFinite(v.km) ? v.km : 1e15;
}

export function worst(vs: Violation[]): Violation | null {
	let w: Violation | null = null;
	for (const v of vs) if (!w || score(v) > score(w)) w = v;
	return w;
}

export function describe(v: Violation | null): string {
	if (!v) return 'ok';
	const px = Number.isFinite(v.px) ? `${v.px.toFixed(1)} px` : Number.isNaN(v.px) ? '' : 'inf px';
	const km = Number.isFinite(v.km) ? `${v.km.toFixed(1)} km` : '';
	return `${v.inv} jd ${v.t0.toFixed(5)}..${v.t1.toFixed(5)} ${px} ${km} ${v.note ?? ''}`.trim();
}

function subV(a: Readonly<Vec3>, b: Readonly<Vec3>): Vec3 {
	return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}
function dot(a: Readonly<Vec3>, b: Readonly<Vec3>): number {
	return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}
function cross(a: Readonly<Vec3>, b: Readonly<Vec3>): Vec3 {
	return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}
function norm(a: Readonly<Vec3>): Vec3 {
	const l = Math.hypot(a[0], a[1], a[2]);
	return [a[0] / l, a[1] / l, a[2] / l];
}
