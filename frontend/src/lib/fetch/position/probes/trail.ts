/**
 * Probe trails, computed on demand. The trail at a date is the ephemeris over
 * `[jd − span, jd]` in the frame of the probe's parent. A closed orbit spans
 * its last revolution, the time back from `jd` over which the probe's own
 * positions sweep a full turn about the frame body; anything else spans one
 * chunk of the head's zone.
 *
 * The window is cut into pieces only where the data can jump: a sub-chunk edge
 * with a Kepler side, a change of record, a gap, and touchdown. Each piece is
 * sampled from its own structure. A Kepler piece takes a fixed grid in
 * eccentric anomaly. A Chebyshev sub-chunk takes a dyadic split in time,
 * bounded by its coefficients. The tolerance is a fixed angle seen from the
 * frame body, finer where the camera is near. Every sample is a pure function
 * of its record, the tolerance and the camera, so the trail does not depend on
 * how the clock got to `jd`. Two pieces that do not meet within the tolerance
 * have a gap between them: the trail never draws a segment the probe did not
 * fly.
 *
 * Positions are in scene units, relative to the frame body.
 */

import { SUN_ID } from '#lib/constants.ts';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { solveKepler, solveKeplerHyperbolic } from '#lib/math/orbit/solvers.ts';
import {
	PROBE_METHOD_CHEBYSHEV,
	PROBE_METHOD_KEPLER_DRIFT,
	PROBE_METHOD_KEPLER_PURE,
	PROBE_METHOD_UNCOVERABLE
} from '#lib/fetch/position/format.ts';
import type {
	ChebyshevSub,
	KeplerDriftElts,
	KeplerPureElts,
	Probe,
	SubChunk
} from '#lib/fetch/position/probes/parse.ts';
import {
	findSubChunkIndex,
	jdToEt,
	kmToScenePosition,
	probeSubPositionKm,
	probeSubStateKm
} from '#lib/fetch/position/probes/propagate.ts';
import {
	pickFrameFix,
	type FrameFix,
	type FrameRecord,
	type PendingChunk,
	type ProbeStore
} from '#lib/fetch/position/probes/store.ts';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';

type Vec3 = [number, number, number];

/** A frame a trail is drawn in other than its samples'. `id` names it, so
 *  what the trail keeps per frame outlives the function a request carries. */
export interface CameraFrame {
	id: string;
	/** A sample at `et`, in scene units, in this frame. */
	at: (et: number, x: number, y: number, z: number) => Vec3;
}

/** One halo period is ~180 d; a little more closes the loop. */
export const LAGRANGE_TRAIL_SPAN_DAYS = 200;
/** Escape trail length as a share of the distance from the Sun. */
export const ESCAPE_TRAIL_SUN_SHARE = 0.35;
/** An escape trail goes past its oldest data on a solar conic, but not
 *  nearer the Sun than this, km: outside Neptune's orbit and Hill sphere, no
 *  planet bends the path. */
export const ESCAPE_CONIC_MIN_KM = 32 * AU_KM;
/** Shortest orbit a trail is drawn for, in seconds. Nothing orbits a body
 *  faster than about an hour and a half; a fit that says so is broken. */
const MIN_PERIOD_S = 600;
/** Share of its frame body's radius a flying craft's head may be within
 *  before its data counts as broken: the body's shape keeps a real orbit
 *  further out. */
const INSIDE_SHARE = 0.5;
/** The same where the body's radius is not known: nothing flies within 10 m
 *  of a body's centre. */
const INSIDE_MIN_SCENE = kmToScene(0.01);
/** Longest stretch of descent a landed craft keeps behind it. */
const LANDED_TRAIL_DAYS = 1;
/** Sampling tolerance as a share of the distance from the frame body: a
 *  chord errs by at most this angle seen from there. */
const SCALE_TOLERANCE = 2 ** -11;
/** A Kepler grid scales with the periapsis distance, floored at this share
 *  of the semi-major axis. */
const PERIAPSIS_FLOOR = 0.01;
/** Edge samples sit this far inside their sub-chunk, in seconds, so that
 *  their date in UTC still falls on their own side. */
export const EDGE_MARGIN_S = 0.005;
/** Coverage search steps back this far past an edge, in seconds. */
const STEP_BACK_S = 1e-4;
/** Most samples one trail holds. A window that needs more is sampled again
 *  at a tolerance four times coarser, up to {@link TOL_STEPS} times: first
 *  the base tolerance, then the camera's. */
export const MAX_TRAIL_SAMPLES = 8192;
const TOL_STEPS = 6;
/** Largest Kepler grid per orbit. */
const MAX_KEPLER_GRID = 2 ** 14;
/** Most extra halvings a close camera asks of a grid interval. */
const MAX_REFINE = 10;
/** Most pieces one window walks. */
const MAX_PIECES = 4096;
/** A hidden trail keeps the chunks it holds this long, in ms: a focus switch
 *  or a fade hides it for a frame or two, and a refetch would shrink it. */
export const HOLD_GRACE_MS = 5000;

/** One trail sample: ET seconds and the place in the frame, scene units. */
export interface TrailSample {
	et: number;
	x: number;
	y: number;
	z: number;
}

/** What one trail shows at a date. */
export interface TrailWindow {
	/** Newest first; the head (the body itself) comes before them. */
	samples: TrailSample[];
	/** Indices `i` with no segment drawn into `samples[i]` from the vertex
	 *  before it (the head for `i = 0`). Ascending. */
	gaps: number[];
	/** How far the fade reaches, from over the near part of the trail as
	 *  any trail fades (0) to over its full length (1): a Lagrange trail, an
	 *  escape trail, and between them a trail that is becoming one or has just
	 *  stopped being one, in steps. */
	fullReach: number;
	/** Index of the first sample of the extrapolated piece; `samples.length`
	 *  when there is none. */
	model: number;
	/** The base tolerance as a multiple of its own: above 1 where the window
	 *  needs more than {@link MAX_TRAIL_SAMPLES} at the base. */
	scale: number;
	/** The camera's tolerance as a multiple of the one asked: above 1 only
	 *  where even the coarsest base does not fit. */
	viewScale: number;
}

export interface TrailRequest {
	jd: number;
	frameKey: string;
	/** The placer has the craft in the Lagrange envelope: the trail is swept
	 *  and refined in the Sun–Earth frame. How much of that frame's turn it is
	 *  drawn with is {@link ProbeTrail.turnShare}. */
	lagrange: boolean;
	/** ET of touchdown while the craft stands on a body. */
	landedFromEt?: number;
	/** The body, relative to the frame body. */
	head: Readonly<Vec3>;
	/** Camera relative to the frame body, or null for no close-up refinement:
	 *  in the frame of {@link toCameraFrame} where there is one. */
	camera: Readonly<Vec3> | null;
	/** For a trail drawn in another frame than its samples': that frame, up to
	 *  one turn of the whole trail. `camera` is given in it, and the revolution
	 *  is swept in it. */
	toCameraFrame?: CameraFrame;
	/** Most that frame turns against the samples' frame, rad/s: a straight
	 *  leg bends there, which the chord error counts. */
	spin?: number;
	/** Chord error allowed per unit of distance from the camera, radians. */
	tolAngle: number;
	/** Radius of the frame body, scene units; 0 when it has none. */
	frameRadius: number;
	/** For a trail that may turn into or out of a Lagrange one: whether a
	 *  place at `et`, in the samples' frame and units, is in the Lagrange
	 *  envelope, the frame a Lagrange trail is drawn and swept in, the most
	 *  that frame turns, rad/s, and the Sun–Earth line's longitude at `et`,
	 *  rad, which it turns by. */
	envelope?: {
		inside: (et: number, x: number, y: number, z: number) => boolean;
		frame: CameraFrame;
		spin: number;
		lon: (et: number) => number;
	};
}

/** A stretch of one record that is sampled as one structure. */
interface Piece {
	record: FrameRecord;
	/** First and last sub-chunk; one for Kepler, a run for Chebyshev. */
	i0: number;
	i1: number;
	kepler: boolean;
	tS: number;
	tE: number;
	/** Where the piece's own coverage starts: `tS`, or before it when the
	 *  window cuts the piece. */
	cS: number;
	/** `tS` / `tE` are data edges: an edge sample is taken there. */
	startEdge: boolean;
	endEdge: boolean;
	/** The next older piece ends where this one starts. */
	contiguous: boolean;
}

/** Samples of one sub-chunk under one GM, keyed by ET, and the chord error
 *  of each node of its Chebyshev split. `oldPts` and `oldDevs` hold what the
 *  last window read; a read moves an entry into `pts` or `devs`. */
interface SubMemo {
	pts: Map<number, TrailSample>;
	devs: Map<number, number>;
	oldPts?: Map<number, TrailSample>;
	oldDevs?: Map<number, number>;
	bounds?: CurveBounds;
	/** For an escape conic: the hyperbola it follows, null for none. */
	hyp?: Hyperbola | null;
}

function memoPoint(memo: SubMemo, et: number): TrailSample | undefined {
	const hit = memo.pts.get(et) ?? memo.oldPts?.get(et);
	if (hit) memo.pts.set(et, hit);
	return hit;
}

function memoDev(memo: SubMemo, key: number): number | undefined {
	const hit = memo.devs.get(key) ?? memo.oldDevs?.get(key);
	if (hit !== undefined) memo.devs.set(key, hit);
	return hit;
}

/** What the current window reads, carried into the next one. Nothing else is
 *  kept: a sample or a sub-chunk the new window does not read is dropped. */
class SampleMemo {
	/** The tolerance floor and frame spin the memo's errors were read with. */
	floor = 0;
	spin = 0;
	private cur = new Map<Probe, Map<string, SubMemo>>();
	private prev = new Map<Probe, Map<string, SubMemo>>();

	sub(probe: Probe, idx: number, mu: number): SubMemo {
		return this.get(probe, `${idx}|${mu}`);
	}

	/** Samples of the escape conic from `et` in sub-chunk `idx`. */
	conic(probe: Probe, idx: number, et: number, mu: number): SubMemo {
		return this.get(probe, `c${idx}|${et}|${mu}`);
	}

	private get(probe: Probe, key: string): SubMemo {
		let subs = this.cur.get(probe);
		let memo = subs?.get(key);
		if (memo) return memo;
		const old = this.prev.get(probe)?.get(key);
		memo = { pts: new Map(), devs: new Map() };
		if (old) {
			memo.oldPts = old.pts;
			memo.oldDevs = old.devs;
			memo.bounds = old.bounds;
			memo.hyp = old.hyp;
		}
		if (!subs) this.cur.set(probe, (subs = new Map()));
		subs.set(key, memo);
		return memo;
	}

	/** End a window: what it did not read goes. */
	flip(): void {
		for (const subs of this.cur.values()) {
			for (const memo of subs.values()) {
				memo.oldPts = undefined;
				memo.oldDevs = undefined;
			}
		}
		this.prev = this.cur;
		this.cur = new Map();
	}

	clear(): void {
		if (this.cur.size > 0) this.cur = new Map();
		if (this.prev.size > 0) this.prev = new Map();
	}
}

function pow2Floor(x: number): number {
	return 2 ** Math.floor(Math.log2(x));
}

function pow2Ceil(x: number): number {
	return 2 ** Math.ceil(Math.log2(x));
}

interface Point {
	x: number;
	y: number;
	z: number;
}

/** Distance from `p` to the segment `a`–`b`. */
function segmentDistance(p: Readonly<Vec3>, a: Point, b: Point): number {
	const abx = b.x - a.x;
	const aby = b.y - a.y;
	const abz = b.z - a.z;
	const len2 = abx * abx + aby * aby + abz * abz;
	const u =
		len2 > 0
			? Math.max(
					0,
					Math.min(1, ((p[0] - a.x) * abx + (p[1] - a.y) * aby + (p[2] - a.z) * abz) / len2)
				)
			: 0;
	return Math.hypot(p[0] - a.x - u * abx, p[1] - a.y - u * aby, p[2] - a.z - u * abz);
}

function distance(a: TrailSample, b: TrailSample): number {
	return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
}

/** Largest angle one step of a sweep table may turn through, rad: well
 *  under π, so the angle between two positions is the angle swept. */
const SWEEP_STEP = Math.PI / 8;
/** Most steps one Chebyshev segment, or one Kepler orbit, is read at. */
const SWEEP_MAX_STEPS = 256;
/** Most points one Kepler sub-chunk's sweep is read at. */
const SWEEP_MAX_POINTS = 2 ** 16;

/** The angle a sub-chunk's position sweeps about the frame centre: at each
 *  time `t[k]`, the angle swept since the sub-chunk's start, `cum[k]`, and
 *  the distance from the centre, `r[k]` (NaN where there is no position). */
interface Sweep {
	t: Float64Array;
	cum: Float64Array;
	r: Float64Array;
}

/** Sweeps per sub-chunk, GM and frame. A function of the data alone, kept
 *  while its chunk is. */
const sweeps = new WeakMap<
	Probe,
	{ mu: number; frame: string | undefined; subs: (Sweep | null | undefined)[] }[]
>();

function sweepOf(
	probe: Probe,
	idx: number,
	mu: number,
	frame: CameraFrame | undefined
): Sweep | null {
	let sets = sweeps.get(probe);
	if (!sets) sweeps.set(probe, (sets = []));
	let k = sets.findIndex((s) => s.frame === frame?.id);
	if (k < 0 || sets[k].mu !== mu) {
		if (k < 0) k = sets.length;
		sets[k] = { mu, frame: frame?.id, subs: [] };
	}
	const held = sets[k];
	let sw = held.subs[idx];
	if (sw === undefined) held.subs[idx] = sw = buildSweep(probe, idx, mu, frame);
	return sw;
}

/**
 * The sweep of one sub-chunk, each step turning through at most
 * {@link SWEEP_STEP}, so that the angle between two read positions is the
 * angle swept between them. Steps are as long as the fit allows, so a table
 * costs about as many reads as the sub-chunk has turns. A Chebyshev segment
 * edge sweeps nothing: a step in the data there is a gap in the trail.
 */
function buildSweep(
	probe: Probe,
	idx: number,
	mu: number,
	frame: CameraFrame | undefined
): Sweep | null {
	const sub = probe.subChunks[idx];
	const start = probe.subStartEt[idx];
	const end = probe.subEndEt[idx];
	if (!hasPositions(sub, mu) || !(end > start)) return null;
	const turn = frame?.at;
	const km = (et: number) => probeSubPositionKm(probe, idx, et, mu);
	const at = (et: number): Vec3 | null => {
		const p = km(et);
		return p && turn ? turn(et, ...kmToScenePosition(p)) : p;
	};
	const t: number[] = [];
	const cum: number[] = [];
	const r: number[] = [];
	let prev: Vec3 | null = null;
	let sum = 0;
	const read = (et: number, jump: boolean, pKm: Vec3 | null) => {
		const p = pKm && turn ? turn(et, ...kmToScenePosition(pKm)) : pKm;
		if (p && prev && !jump) sum += swept(at, t[t.length - 1], prev, et, p, 0);
		prev = p;
		t.push(et);
		cum.push(sum);
		r.push(p ? Math.hypot(...p) : NaN);
	};
	if (sub.method !== PROBE_METHOD_CHEBYSHEV) {
		const n = keplerMeanMotion(sub, mu);
		if (!(sub.e < 1)) return null;
		const { e, m0 } = sub;
		// dν/dE is largest at periapsis: √((1 + e)/(1 − e)).
		const perOrbit = Math.min(
			SWEEP_MAX_STEPS,
			pow2Ceil(((2 * Math.PI) / SWEEP_STEP) * Math.sqrt((1 + e) / (1 - e)))
		);
		const dE = (2 * Math.PI) / perOrbit;
		// A fit that turns faster than any orbit (a broken one) sweeps a turn
		// per period on average; read point by point it would need millions.
		if (((end - start) * n * perOrbit) / (2 * Math.PI) > SWEEP_MAX_POINTS) {
			return {
				t: Float64Array.of(start, end),
				cum: Float64Array.of(0, n * (end - start)),
				r: Float64Array.of(NaN, NaN)
			};
		}
		const tA = start + sub.tAnchorOffsetS;
		const time = (k: number) => tA + (k * dE - e * Math.sin(k * dE) - m0) / n;
		read(start, false, km(start));
		let k = Math.floor(solveKepler(m0 + n * (start - tA), e) / dE);
		while (time(k) > start) k--;
		for (k++; time(k) < end; k++) read(time(k), false, km(time(k)));
		read(end, false, km(end));
	} else {
		const { coeffs, coeffsPerAxis: N, nSeg } = sub;
		const segDt = (end - start) / nSeg;
		const first: Vec3 = [0, 0, 0];
		const final: Vec3 = [0, 0, 0];
		for (let seg = 0; seg < nSeg; seg++) {
			// |T_k'| ≤ k² on [−1, 1]: the segment's arc length is at most `arc`
			// km. Its ends are T_k(±1) = (±1)^k.
			let arc2 = 0;
			for (let axis = 0; axis < 3; axis++) {
				const base = seg * 3 * N + axis * N;
				let v = 0;
				first[axis] = final[axis] = coeffs[base];
				for (let k = 1; k < N; k++) {
					const c = coeffs[base + k];
					v += k * k * Math.abs(c);
					first[axis] += k % 2 === 0 ? c : -c;
					final[axis] += c;
				}
				arc2 += 4 * v * v;
			}
			const arc = Math.sqrt(arc2);
			const s0 = start + seg * segDt;
			const last = seg === nSeg - 1 ? end : s0 + segDt - EDGE_MARGIN_S;
			let et = s0;
			let p: Vec3 | null = finite(first) ? [...first] : null;
			read(et, seg > 0, p);
			for (;;) {
				const r = p ? Math.hypot(...p) : 0;
				const step = arc > 0 ? (segDt * SWEEP_STEP * r) / ((1 + SWEEP_STEP) * arc) : segDt;
				et += Math.max(step, segDt / SWEEP_MAX_STEPS);
				if (et >= last) break;
				p = km(et);
				read(et, false, p);
			}
			read(last, false, finite(final) ? [...final] : null);
		}
	}
	return { t: Float64Array.from(t), cum: Float64Array.from(cum), r: Float64Array.from(r) };
}

function finite(v: Readonly<Vec3>): boolean {
	return Number.isFinite(v[0]) && Number.isFinite(v[1]) && Number.isFinite(v[2]);
}

/** Most halvings of a step that turns through more than {@link SWEEP_STEP}:
 *  near the centre the coefficients bound no step. */
const SWEEP_MAX_SPLIT = 16;

/** Angle swept from `a` at `ta` to `b` at `tb`, halving the step while it
 *  turns through more than {@link SWEEP_STEP}. */
function swept(
	at: (et: number) => Vec3 | null,
	ta: number,
	a: Vec3,
	tb: number,
	b: Vec3,
	depth: number
): number {
	const angle = angleBetween(a, b);
	if (angle <= SWEEP_STEP || depth >= SWEEP_MAX_SPLIT) return angle;
	const tm = (ta + tb) / 2;
	const m = at(tm);
	if (!m) return angle;
	return swept(at, ta, a, tm, m, depth + 1) + swept(at, tm, m, tb, b, depth + 1);
}

function angleBetween(a: Readonly<Vec3>, b: Readonly<Vec3>): number {
	const cx = a[1] * b[2] - a[2] * b[1];
	const cy = a[2] * b[0] - a[0] * b[2];
	const cz = a[0] * b[1] - a[1] * b[0];
	return Math.atan2(Math.hypot(cx, cy, cz), a[0] * b[0] + a[1] * b[1] + a[2] * b[2]);
}

/** Angle swept from the sub-chunk's start to `et`, linear inside a step. */
function sweptAt(sw: Sweep, et: number): number {
	const { t, cum } = sw;
	const n = t.length;
	if (et <= t[0]) return 0;
	if (et >= t[n - 1]) return cum[n - 1];
	let lo = 0;
	let hi = n - 1;
	while (hi - lo > 1) {
		const mid = (lo + hi) >>> 1;
		if (t[mid] <= et) lo = mid;
		else hi = mid;
	}
	return cum[lo] + ((cum[hi] - cum[lo]) * (et - t[lo])) / (t[hi] - t[lo]);
}

/** Earliest time where the angle swept since the sub-chunk's start reaches
 *  `angle`, the inverse of {@link sweptAt}. */
function sweptTime(sw: Sweep, angle: number): number {
	const { t, cum } = sw;
	let lo = 0;
	let hi = t.length - 1;
	while (hi - lo > 1) {
		const mid = (lo + hi) >>> 1;
		if (cum[mid] < angle) lo = mid;
		else hi = mid;
	}
	const d = cum[hi] - cum[lo];
	return d > 0 ? t[lo] + ((t[hi] - t[lo]) * (angle - cum[lo])) / d : t[lo];
}

/** How far back a trail reaches, and what it reads to get there. */
interface Reach {
	t0: number;
	/** A full turn was swept before the limit. */
	closed: boolean;
	/** Where an open leg past a hole would end the trail, for one that goes
	 *  on through it; NaN where none does. */
	bound: number;
	/** ET range read per zone: the zones of the records that answer, and
	 *  every zone of the frame over a stretch where none does. Owned by the
	 *  walk and rewritten by the next reach. */
	zones: Map<string, [number, number]>;
}

/** A stretch of the walk back: one sub-chunk of the record that answers
 *  there, or a stretch where none does (`zone` null: any zone of the frame
 *  may answer once its chunk is held). */
interface Step {
	zone: string | null;
	/** Chunks still to come at the newest end of a stretch no held record
	 *  answers: what lies there is unknown yet. The one in the zone the craft's
	 *  newer data is in stands for the whole stretch (`fromEt` -Infinity), whose
	 *  chunks that zone is likely to hold. */
	pending: readonly PendingChunk[] | null;
	/** No positions here (not {@link hasPositions}, or no record answers): the
	 *  trail draws a gap. */
	gap: boolean;
	lo: number;
	hi: number;
	sw: Sweep | null;
	/** Angle swept to `hi`, and over the whole step. */
	atHi: number;
	full: number;
	/** The sub-chunk read, for a sweep in another frame; null for a gap. */
	sub: { probe: Probe; idx: number; mu: number } | null;
}

/** Share of a trail's limit that a leg past a hole is read over to tell an
 *  orbit from an open path. */
const LEG_SHARE = 1 / 4;
/** Least angle a leg sweeps for the shape of its path to be read. */
const LEG_MIN_FIT = Math.PI / 16;
/** Below that, an orbit's distance changes at most this many times as fast
 *  as its angle (in log, per radian: e/√(1 − e²) is 7 at e = 0.99). */
const LEG_MAX_SPREAD = 8;

/** What a leg past a hole is, read off its own positions, and the ranges
 *  read to tell: `[zone, lo, hi]`, zone null for a stretch where no record
 *  answers. */
interface Leg {
	closed: boolean;
	/** A chunk the leg reads is still to come: its shape is unknown yet. */
	pending: boolean;
	read: [string | null, number, number][];
}

/**
 * The orbit equation of a conic, 1/r = A + B cos θ + C sin θ, fit to a
 * leg's positions by least squares, with θ the angle swept. It holds for an
 * ellipse and a hyperbola alike and needs no GM: the shape alone tells them
 * apart (e = √(B² + C²)/A), where a fitted energy is noise.
 */
class ConicFit {
	swept = 0;
	private n = 0;
	private rMin = Infinity;
	private rMax = 0;
	/** Normal equations, in 1/r over the first distance read. */
	private readonly m = new Float64Array(9);
	private readonly v = new Float64Array(3);
	private scale = NaN;

	/** Add the part `[lo, hi]` of a sweep table, newest first. True once the
	 *  leg has swept a full turn. */
	add(sw: Sweep, lo: number, hi: number): boolean {
		const { t, cum, r } = sw;
		const top = sweptAt(sw, hi);
		const b = [1, 0, 0];
		for (let i = 0; i < t.length; i++) {
			if (t[i] < lo || t[i] > hi || !(r[i] > 0)) continue;
			if (Number.isNaN(this.scale)) this.scale = r[i];
			const theta = this.swept + top - cum[i];
			const u = this.scale / r[i];
			b[1] = Math.cos(theta);
			b[2] = Math.sin(theta);
			for (let a = 0; a < 3; a++) {
				this.v[a] += b[a] * u;
				for (let c = 0; c < 3; c++) this.m[3 * a + c] += b[a] * b[c];
			}
			this.n++;
			this.rMin = Math.min(this.rMin, r[i]);
			this.rMax = Math.max(this.rMax, r[i]);
		}
		this.swept += top - sweptAt(sw, lo);
		return this.swept >= 2 * Math.PI;
	}

	/** The leg is part of an orbit. */
	closed(): boolean {
		if (this.swept >= 2 * Math.PI) return true;
		const spread = this.n > 0 ? Math.log(this.rMax / this.rMin) : 0;
		if (this.n < 5 || this.swept < LEG_MIN_FIT) return spread <= LEG_MAX_SPREAD * this.swept;
		const [A, B, C] = solve3(this.m, this.v);
		return A > 0 && B * B + C * C < A * A;
	}
}

/** Solve `m x = v` for a 3×3 `m` by Cramer's rule; NaN when singular. */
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
 * The walk back from a head sub-chunk over what answers at each date (the
 * placer's rule, {@link pickFrameFix}), newest first. A function of the data,
 * so it is kept while the head stays in its sub-chunk and the record that
 * bounds it below does not change, and it is grown only as far as a span asks:
 * a frame then sums the steps' angles.
 */
class Walked {
	readonly steps: Step[] = [];
	readonly zones = new Map<string, [number, number]>();
	/** The last reach and what it was asked for: a paused clock asks again. */
	last: { tEnd: number; limit: number; through: boolean; reach: Reach } | null = null;
	/** Every zone that may answer in the frame, for a stretch where none does. */
	readonly frameZones: string[];
	/** Where the head's own record stops answering below. */
	private readonly floor: number;
	/** Where the walk has got to, and the run of contiguous sub-chunks of one
	 *  record it is in. */
	private t: number;
	private cur: { record: FrameRecord; i: number; floor: number } | null;
	/** {@link leg} per first step of the leg. */
	private readonly legs = new Map<number, Leg>();
	/** A reach read a step that met a chunk still to come: what it read is
	 *  not the data's, and changes when the chunk lands or is given up on,
	 *  which the records do not tell. */
	waits = false;
	/** A step met a chunk still to come, read or not: the walk is the data's
	 *  only while the store's version stays. */
	private metPending = false;

	constructor(
		readonly head: FrameFix,
		readonly records: FrameRecord[],
		readonly frame: CameraFrame | undefined,
		tEnd: number,
		zonesOfFrame: readonly string[],
		/** How far back a leg past a hole is read, seconds. */
		readonly legSpan: number,
		/** Of the zones given, those whose chunk at a date is still to come. */
		private readonly pendingAt: (zones: readonly string[], et: number) => readonly PendingChunk[],
		/** Store version the walk reads. */
		private readonly version: number
	) {
		this.t = tEnd;
		this.floor = headFloor(records, head, tEnd);
		this.cur = { record: head.record, i: head.subIdx, floor: this.floor };
		this.frameZones = [...new Set([...zonesOfFrame, ...records.map((r) => r.zone)])];
	}

	holds(
		head: FrameFix,
		records: FrameRecord[],
		frame: CameraFrame | undefined,
		tEnd: number,
		legSpan: number,
		version: number
	): boolean {
		if (this.waits || (this.metPending && version !== this.version)) return false;
		if (head.record !== this.head.record || head.subIdx !== this.head.subIdx) return false;
		if (frame?.id !== this.frame?.id || legSpan !== this.legSpan) return false;
		if (!sameList(records, this.records)) return false;
		return headFloor(records, head, tEnd) === this.floor;
	}

	/** Step `k`, walked now if it was not yet. */
	step(k: number): Step | null {
		while (this.steps.length <= k) {
			const s = this.next();
			if (!s) return null;
			this.steps.push(s);
		}
		return this.steps[k];
	}

	/**
	 * The leg of data from step `k` back to the next hole, read over
	 * {@link legSpan} at most: a full turn there, or a path the orbit
	 * equation fits as an ellipse, is an orbit. A Kepler sub-chunk with no
	 * sweep is a hyperbola. A function of the data next to the hole, so it
	 * holds whatever the date: the limit does not cut it. The shape is read
	 * in the samples' own frame, whatever frame the walk sweeps in: a halo,
	 * which loops round L1 or L2 in the Sun–Earth frame and fits no conic
	 * about Earth there, is a near circle about Earth in it, and a flyby a
	 * hyperbola.
	 */
	leg(k: number): Leg {
		let leg = this.legs.get(k);
		if (leg) return leg;
		const from = this.steps[k].hi - this.legSpan;
		const fit = new ConicFit();
		const read: Leg['read'] = [];
		let open = false;
		let pending = false;
		for (let j = k; ; j++) {
			const s = this.step(j);
			if (!s || !(s.hi > from)) break;
			const lo = Math.max(s.lo, from);
			if (s.pending) {
				for (const c of s.pending) read.push([c.zone, Math.max(lo, c.fromEt), s.hi]);
				pending = true;
				break;
			}
			read.push([s.zone, lo, s.hi]);
			if (s.gap) break;
			const sw = this.frame && s.sub ? sweepOf(s.sub.probe, s.sub.idx, s.sub.mu, undefined) : s.sw;
			if (!sw) {
				open = true;
				break;
			}
			if (fit.add(sw, lo, s.hi)) break;
		}
		leg = { closed: !open && !pending && fit.closed(), pending, read };
		this.legs.set(k, leg);
		return leg;
	}

	private next(): Step | null {
		if (!(this.t > -Infinity) || this.steps.length >= MAX_PIECES) return null;
		const { records } = this;
		if (!this.cur) {
			const fix = pickFrameFix(records, this.t - STEP_BACK_S);
			if (!fix) {
				let end = -Infinity;
				for (const r of records) end = Math.max(end, coverageEndBefore(r, this.t - STEP_BACK_S));
				const newer = this.steps[this.steps.length - 1]?.zone ?? this.head.record.zone;
				const waiting = this.pendingAt(this.frameZones, this.t - STEP_BACK_S).map((c) =>
					c.zone === newer ? { ...c, fromEt: -Infinity } : c
				);
				if (waiting.length > 0) this.metPending = true;
				const step = {
					zone: null,
					pending: waiting.length > 0 ? waiting : null,
					gap: true,
					lo: end,
					hi: this.t,
					sw: null,
					atHi: 0,
					full: 0,
					sub: null
				};
				this.t = end;
				return step;
			}
			const floor = floorBelow(records, fix.record, this.t);
			this.cur = { record: fix.record, i: fix.subIdx, floor };
		}
		const { record, i, floor } = this.cur;
		const starts = record.probe.subStartEt;
		const start = Math.max(starts[i], floor);
		const sw = sweepOf(record.probe, i, record.mu, this.frame);
		const atHi = sw ? sweptAt(sw, this.t) : 0;
		const full = sw ? atHi - sweptAt(sw, start) : 0;
		const gap = !hasPositions(record.probe.subChunks[i], record.mu);
		const step = {
			zone: record.zone,
			pending: null,
			gap,
			lo: start,
			hi: this.t,
			sw,
			atHi,
			full,
			sub: { probe: record.probe, idx: i, mu: record.mu }
		};
		this.t = start;
		// Nothing else answers between contiguous sub-chunks of one record.
		const run = start === starts[i] && i > 0 && record.probe.subEndEt[i - 1] === starts[i];
		if (run) this.cur.i = i - 1;
		else this.cur = null;
		return step;
	}
}

/** Where the head's record stops answering below `tEnd`: its own start, or
 *  where a record ranked higher last answered. */
function headFloor(records: FrameRecord[], head: FrameFix, tEnd: number): number {
	return Math.max(head.record.fromEt, higherCoverageEnd(records, head.record, tEnd));
}

/** Where `record`, which answers {@link STEP_BACK_S} below `t`, stops
 *  answering below `t`. A higher record whose coverage ends at `t` itself
 *  answers only over a sliver the step back went past, so the floor is read
 *  below it: at `t` the walk would make no headway. */
function floorBelow(records: FrameRecord[], record: FrameRecord, t: number): number {
	const floor = Math.max(record.fromEt, higherCoverageEnd(records, record, t));
	if (floor < t) return floor;
	return Math.max(record.fromEt, higherCoverageEnd(records, record, t - STEP_BACK_S));
}

/**
 * How far back from `tEnd` a trail reaches, to `limit`. It stops where the
 * position has swept one full turn about the frame centre: a closed orbit's
 * last revolution, read off the positions, which hold for perturbed and poor
 * fits where a two-body energy is noise. A jump at a sub-chunk edge sweeps
 * nothing. An open orbit, a flyby or a departure never closes before the
 * limit; a departure after an orbit phase closes one loop into the orbit it
 * left.
 *
 * A hole in the data (a stretch {@link Step.gap}) sweeps nothing, and the
 * angle across it is unknown. The sum goes on across it into a leg that is
 * an orbit by its own shape ({@link Walked.leg}), which then closes the turn
 * as if the hole were not there, however short the leg. An open leg past a
 * hole ends the trail there: how much of it the last revolution holds is
 * unknown, and drawing it whole would drop it in one frame once the newer
 * data closes a turn by itself (a capture with a hole before the orbit), or
 * draw another flyby. Each leg's reading is fixed by its data, so the span
 * moves with the date.
 *
 * `through`: a trail cut by length, where a hole is the chord across it,
 * goes on past an open leg too; {@link Reach.bound} keeps where the bound
 * trail would end, which its cut starts from.
 */
function reachOf(walked: Walked, tEnd: number, limit: number, through: boolean): Reach {
	const last = walked.last;
	if (last && last.tEnd === tEnd && last.limit === limit && last.through === through) {
		return last.reach;
	}
	const zones = walked.zones;
	for (const range of zones.values()) {
		range[0] = Infinity;
		range[1] = -Infinity;
	}
	const widen = (z: string, lo: number, hi: number): void => {
		const range = zones.get(z);
		if (!range) zones.set(z, [lo, hi]);
		else {
			range[0] = Math.min(range[0], lo);
			range[1] = Math.max(range[1], hi);
		}
	};
	// Steps of one zone in a row widen one range: a long trail walks hundreds.
	const run: { zone: string | null; lo: number; hi: number } = {
		zone: null,
		lo: Infinity,
		hi: -Infinity
	};
	const flush = () => {
		if (run.zone !== null) widen(run.zone, run.lo, run.hi);
		run.zone = null;
	};
	const note = (z: string | null, lo: number, hi: number): void => {
		if (z === null) {
			flush();
			for (const f of walked.frameZones) widen(f, lo, hi);
		} else if (z === run.zone) {
			run.lo = Math.min(run.lo, lo);
			run.hi = Math.max(run.hi, hi);
		} else {
			flush();
			run.zone = z;
			run.lo = lo;
			run.hi = hi;
		}
	};
	const got = sweepBack(walked, tEnd, limit, through, note);
	flush();
	for (const [z, range] of zones) if (range[0] > range[1]) zones.delete(z);
	const reach = { ...got, zones };
	walked.last = { tEnd, limit, through, reach };
	return reach;
}

/** {@link reachOf} from `from`, at or before the walk's head, with what it
 *  reads told to `note` (zone null: every zone of the frame). */
function sweepBack(
	walked: Walked,
	from: number,
	limit: number,
	through: boolean,
	note: (zone: string | null, lo: number, hi: number) => void
): Omit<Reach, 'zones'> {
	const TURN = 2 * Math.PI;
	let need = TURN;
	let t0 = limit;
	let closed = false;
	let bound = NaN;
	let inHole = false;
	let first = true;
	let runZone: string | null = null;
	let runLo = 0;
	let runHi = 0;
	const flush = () => {
		if (runZone !== null) note(runZone, runLo, runHi);
		runZone = null;
	};
	const steps = walked.steps;
	for (let k = 0; ; k++) {
		const step = k < steps.length ? steps[k] : walked.step(k);
		if (!step) break;
		if (!(step.lo < from) && !(k === 0 && step.lo === from)) continue;
		const hi = first ? from : step.hi;
		if (!(hi > limit)) break;
		// Steps of one zone in a row widen one range: a long trail walks hundreds.
		if (step.zone !== null && step.zone === runZone && !step.pending) {
			runLo = Math.min(runLo, Math.max(step.lo, limit));
		} else {
			flush();
			if (step.zone !== null && !step.pending) {
				runZone = step.zone;
				runLo = Math.max(step.lo, limit);
				runHi = hi;
			}
		}
		if (step.pending) {
			walked.waits = true;
			// Past a chunk still to come the path is unknown: the trail ends there
			// for now, and holds that chunk, or for the zone of the craft's newer
			// data the stretch no held record answers, as it would every zone
			// there, so its chunks load together.
			for (const c of step.pending) note(c.zone, Math.max(step.lo, limit, c.fromEt), hi);
			t0 = hi;
			break;
		}
		if (step.zone === null) note(null, Math.max(step.lo, limit), hi);
		const head = first;
		first = false;
		if (step.gap) {
			inHole = true;
			continue;
		}
		if (inHole) {
			const leg = walked.leg(k);
			// What told the leg apart is part of what the window reads.
			flush();
			for (const [z, a, b] of leg.read) note(z, a, b);
			if (leg.pending) {
				walked.waits = true;
				t0 = step.hi;
				break;
			}
			if (!leg.closed) {
				if (!through) {
					t0 = step.hi;
					break;
				}
				if (Number.isNaN(bound)) bound = step.hi;
			}
		}
		inHole = false;
		const sw = step.sw;
		if (!sw) continue;
		const lo = Math.max(step.lo, limit);
		const at = head ? sweptAt(sw, hi) : step.atHi;
		const got = !head && lo === step.lo ? step.full : at - sweptAt(sw, lo);
		if (got >= need) {
			t0 = sweptTime(sw, at - need);
			closed = true;
			break;
		}
		need -= got;
	}
	flush();
	return { t0, closed, bound };
}

/** A sub-chunk with positions to draw: not uncoverable, nor a Kepler fit
 *  with no mean motion (no GM, or a drift fit that does not move). */
function hasPositions(
	sub: SubChunk,
	mu: number
): sub is ChebyshevSub | KeplerPureElts | KeplerDriftElts {
	return sub.method === PROBE_METHOD_CHEBYSHEV || keplerMeanMotion(sub, mu) > 0;
}

function keplerMeanMotion(sub: SubChunk, mu: number): number {
	if (sub.method === PROBE_METHOD_KEPLER_DRIFT) return sub.nMeanRadS;
	if (sub.method === PROBE_METHOD_KEPLER_PURE) {
		return mu > 0 ? Math.sqrt(mu / (sub.aKm * sub.aKm * sub.aKm)) : 0;
	}
	return 0;
}

/** Latest time at or before `t` where `record` stops answering, or -Infinity. */
function coverageEndBefore(record: FrameRecord, t: number): number {
	const ends = record.probe.subEndEt;
	let end = -Infinity;
	if (ends.length > 0 && ends[0] <= t) {
		let lo = 0;
		let hi = ends.length - 1;
		while (lo < hi) {
			const mid = (lo + hi + 1) >>> 1;
			if (ends[mid] <= t) lo = mid;
			else hi = mid - 1;
		}
		end = Math.min(ends[lo], record.toEt);
	}
	if (record.toEt <= t && findSubChunkIndex(record.probe, record.toEt - STEP_BACK_S) >= 0) {
		end = Math.max(end, record.toEt);
	}
	return end > record.fromEt ? end : -Infinity;
}

/** Earliest time after `t` where `record` starts answering, or Infinity. */
function coverageStartAfter(record: FrameRecord, t: number): number {
	const starts = record.probe.subStartEt;
	const n = starts.length;
	if (n === 0 || starts[n - 1] <= t) return Infinity;
	let lo = 0;
	let hi = n - 1;
	while (lo < hi) {
		const mid = (lo + hi) >>> 1;
		if (starts[mid] > t) hi = mid;
		else lo = mid + 1;
	}
	const start = Math.max(starts[lo], record.fromEt);
	return start < record.toEt ? start : Infinity;
}

/** Latest end at or before `t` of the coverage of a record ranked above
 *  `record`, which answers up to there: an end a moment before `t` counts. */
function higherCoverageEnd(records: FrameRecord[], record: FrameRecord, t: number): number {
	let end = -Infinity;
	for (const r of records) {
		if (r.rank >= record.rank) break;
		end = Math.max(end, coverageEndBefore(r, t));
	}
	return end;
}

interface Walk {
	pieces: Piece[];
	/** Where coverage older than the oldest piece ends: a window that starts
	 *  before it reads more data. */
	olderEnd: number;
}

/**
 * Cut `[t0, tEnd]` into pieces, newest first. At every date the record that
 * answers is the one {@link pickFrameFix} picks, the placer's rule. The first
 * piece holds `head`, the sub-chunk of `tEnd` itself.
 */
function walkPieces(
	records: FrameRecord[],
	head: FrameFix,
	t0: number,
	tEnd: number,
	endEdge: boolean
): Walk {
	const pieces: Piece[] = [];
	let t = tEnd;
	let fix: FrameFix | null = head;
	let afterGap = false;
	while (t > t0 && pieces.length < MAX_PIECES) {
		const stepped = fix === null;
		fix ??= pickFrameFix(records, t - STEP_BACK_S);
		if (!fix) {
			let end = -Infinity;
			for (const r of records) end = Math.max(end, coverageEndBefore(r, t - STEP_BACK_S));
			afterGap = true;
			if (!(end > t0)) return { pieces, olderEnd: end };
			t = end;
			continue;
		}
		const { record, subIdx } = fix;
		fix = null;
		const subs = record.probe.subChunks;
		const starts = record.probe.subStartEt;
		const ends = record.probe.subEndEt;
		const method = subs[subIdx].method;
		const kepler = method !== PROBE_METHOD_CHEBYSHEV;
		// A record ranked higher answers again where its own coverage ends.
		const floor = stepped
			? floorBelow(records, record, t)
			: Math.max(record.fromEt, higherCoverageEnd(records, record, t));
		if (!hasPositions(subs[subIdx], record.mu)) {
			afterGap = true;
			t = Math.max(starts[subIdx], floor);
			continue;
		}
		let i0 = subIdx;
		if (!kepler) {
			while (
				i0 > 0 &&
				starts[i0] > t0 &&
				ends[i0 - 1] === starts[i0] &&
				subs[i0 - 1].method === PROBE_METHOD_CHEBYSHEV
			) {
				i0--;
			}
		}
		const start = Math.max(starts[i0], floor);
		// The piece starts in the sub-chunk that holds its start.
		while (i0 < subIdx && ends[i0] <= start) i0++;
		if (pieces.length > 0) pieces[pieces.length - 1].contiguous = !afterGap;
		pieces.push({
			record,
			i0,
			i1: subIdx,
			kepler,
			tS: Math.max(start, t0),
			tE: t,
			cS: start,
			startEdge: start > t0,
			endEdge: pieces.length === 0 ? endEdge : true,
			contiguous: false
		});
		afterGap = false;
		t = start;
	}
	return { pieces, olderEnd: t };
}

/** Samples of one piece, newest first, and the grid times either side of
 *  them: the window keeps this list while its ends stay between those. */
interface PieceSamples {
	list: TrailSample[];
	/** Indices into `list` with no segment drawn into them from the one before. */
	gaps?: number[];
	/** First grid time after the newest sample, or a cut before it. */
	next: number;
	/** The newest end keeps this list at or after this time. */
	nextFrom?: number;
	/** The window start `t0` keeps this list in `[tail[0], tail[1])`, for a
	 *  piece the window cuts. */
	tail: [number, number];
}

/** Chord tolerance at `r` from the frame body, scene units: a power of two,
 *  so that it only changes when `r` doubles or halves. Never finer than at
 *  `floor`, the frame body's radius: data inside the body would otherwise
 *  ask for sub-metre chords. */
function epsAt(r: number, floor: number): number {
	return pow2Floor(Math.max(Math.max(r, floor) * SCALE_TOLERANCE, 1e-15));
}

/** Tolerance where two samples meet: the nearer one's. */
function epsBetween(a: TrailSample, b: TrailSample, floor: number): number {
	return epsAt(Math.min(Math.hypot(a.x, a.y, a.z), Math.hypot(b.x, b.y, b.z)), floor);
}

/** Most extra acceleration a frame turning at `spin` rad/s adds to a path at
 *  speed `v` and distance `r` from its axis: Coriolis and centrifugal, the
 *  latter doubled for the turn rate's own change. */
function spinBend(spin: number, v: number, r: number): number {
	return 2 * spin * v + 2 * spin * spin * r;
}

/** Sampling context shared by the pieces of one window. */
interface Sampling {
	memo: SampleMemo;
	camera: Readonly<Vec3> | null;
	toCameraFrame: TrailRequest['toCameraFrame'];
	tolAngle: number;
	/** Multiple of the base tolerance, a power of four. Joins and cuts keep
	 *  the base one. */
	scale: number;
	/** Multiple of the camera's tolerance in `tolAngle`, a power of four. */
	viewScale: number;
	/** Distance from the frame body the base tolerance is never finer than. */
	floor: number;
	/** {@link TrailRequest.spin}, 0 for none. */
	spin: number;
	/** Least distance the camera can move before a refinement choice of this
	 *  window could change, scene units. */
	slack: number;
}

/** Distance from the camera to the chord `a`–`b` as it is drawn. */
function cameraDistance(s: Sampling, cam: Readonly<Vec3>, a: TrailSample, b: TrailSample): number {
	const frame = s.toCameraFrame;
	if (!frame) return segmentDistance(cam, a, b);
	const [ax, ay, az] = frame.at(a.et, a.x, a.y, a.z);
	const [bx, by, bz] = frame.at(b.et, b.x, b.y, b.z);
	return segmentDistance(cam, { x: ax, y: ay, z: az }, { x: bx, y: by, z: bz });
}

/** A chord error `err` is within the tolerance for a camera `d` away. Notes
 *  how far the camera can move before the answer could change. */
function nearEnough(s: Sampling, err: number, d: number): boolean {
	s.slack = Math.min(s.slack, Math.abs(d - err / s.tolAngle));
	return err <= d * s.tolAngle;
}

function evalAt(
	probe: Probe,
	idx: number,
	mu: number,
	memo: SubMemo,
	et: number
): TrailSample | null {
	const hit = memoPoint(memo, et);
	if (hit) return hit;
	const km = probeSubPositionKm(probe, idx, et, mu);
	if (!km) return null;
	const [x, y, z] = kmToScenePosition(km);
	const s: TrailSample = { et, x, y, z };
	memo.pts.set(et, s);
	return s;
}

function tEndOf(p: Piece): number {
	return p.endEdge ? p.tE - EDGE_MARGIN_S : p.tE;
}

/** The part of a piece a window keeps: grid times in `(lo, hi)`. Edge
 *  samples sit on `lo` and `hi`. Where the window cuts the piece, the grid
 *  point at or before `lo` is kept as well, so the trail reaches the window
 *  start; a cut inside the end edge's margin is read at that edge, so the
 *  piece still joins the newer one. */
interface Range {
	lo: number;
	hi: number;
	keep: (et: number) => boolean;
}

function rangeOf(p: Piece): Range {
	const hi = p.endEdge ? p.tE - EDGE_MARGIN_S : p.tE;
	const lo = p.startEdge ? p.tS + EDGE_MARGIN_S : Math.min(p.tS, hi);
	return { lo, hi, keep: (et) => et > lo && et < hi };
}

/** A piece's end edge sample is drawn: its range is not empty, or the window
 *  cuts it inside the edge's margin. */
function endSample(p: Piece, range: Range): boolean {
	return p.endEdge && (range.hi > range.lo || (!p.startEdge && range.hi === range.lo));
}

/** A grid over a sub-chunk: the time of grid point `k`, increasing in `k`,
 *  and an estimate of the grid index at a time. */
interface Grid {
	time: (k: number) => number;
	guess: (t: number) => number;
}

/** Largest `k` with `grid.time(k) <= t`. */
function gridFloor(grid: Grid, t: number): number {
	let k = Math.floor(grid.guess(t));
	while (grid.time(k + 1) <= t) k++;
	while (grid.time(k) > t) k--;
	return k;
}

/** The leaves a window's ends fall in: it keeps its samples while its ends
 *  stay inside them. A cut edge inside such a leaf bounds it too, since the
 *  side of the cut an end is on changes what is drawn. */
interface Ends {
	/** End of the leaf that holds the newest end. */
	next: number;
	/** The newest end stays at or after this. */
	nextFrom?: number;
	/** Bounds of the leaf that holds the oldest end. */
	floor: number;
	floorNext: number;
	/** Time of the tail sample in that leaf: its start, or just past a cut. */
	floorAt: number;
}

/** Note a leaf from `lo` to `hi` if a window end falls in it. */
function noteLeaf(range: Range, lo: number, hi: number, ends: Ends): void {
	if (lo < range.hi && hi >= range.hi) ends.next = Math.min(ends.next, hi);
	if (lo <= range.lo && hi > range.lo) {
		ends.floor = ends.floorAt = lo;
		ends.floorNext = hi;
	}
}

/**
 * Push the samples between grid parameters `uLo` and `uHi` (ends excluded),
 * newest first, halving the interval while the camera is near enough to see
 * its chord error. A grid interval errs by at most `err`; each halving
 * quarters that.
 */
function refine(
	grid: Grid,
	range: Range,
	at: (et: number) => TrailSample | null,
	s: Sampling,
	uLo: number,
	uHi: number,
	lo: TrailSample,
	hi: TrailSample,
	err: number,
	depth: number,
	out: TrailSample[],
	ends: Ends
): void {
	if (hi.et <= range.lo || lo.et >= range.hi) return;
	const cam = s.camera;
	let mid: TrailSample | null = null;
	if (
		cam &&
		depth < MAX_REFINE &&
		out.length < MAX_TRAIL_SAMPLES &&
		!nearEnough(s, err, cameraDistance(s, cam, lo, hi))
	) {
		mid = at(grid.time((uLo + uHi) / 2));
	}
	if (!mid) return noteLeaf(range, lo.et, hi.et, ends);
	const uMid = (uLo + uHi) / 2;
	refine(grid, range, at, s, uMid, uHi, mid, hi, err / 4, depth + 1, out, ends);
	if (range.keep(mid.et)) out.push(mid);
	refine(grid, range, at, s, uLo, uMid, lo, mid, err / 4, depth + 1, out, ends);
}

/** Push the samples of grid points in `range`, newest first, refining each
 *  grid interval near the camera. Returns the leaves the window's ends fall
 *  in. */
function sampleGrid(
	grid: Grid,
	range: Range,
	at: (et: number) => TrailSample | null,
	s: Sampling,
	eps: number,
	out: TrailSample[]
): Ends {
	let kHi = gridFloor(grid, range.hi);
	if (grid.time(kHi) >= range.hi) kHi--;
	const kLo = gridFloor(grid, range.lo) + 1;
	const ends: Ends = { next: Infinity, floor: -Infinity, floorNext: Infinity, floorAt: -Infinity };
	const interval = (k: number): void => {
		const tLo = grid.time(k);
		const tHi = grid.time(k + 1);
		const lo = s.camera && at(tLo);
		const hi = s.camera && at(tHi);
		if (lo && hi) refine(grid, range, at, s, k, k + 1, lo, hi, eps, 0, out, ends);
		else noteLeaf(range, tLo, tHi, ends);
	};
	for (let k = kHi; k >= kLo && out.length < MAX_TRAIL_SAMPLES; k--) {
		// Grid interval [k, k + 1] first: it is newer than point k.
		interval(k);
		const v = at(grid.time(k));
		if (v) out.push(v);
	}
	interval(kLo - 1);
	// An empty range has no leaf at its ends.
	if (ends.next === Infinity) ends.next = grid.time(kHi + 1);
	if (ends.floor === -Infinity) {
		[ends.floor, ends.floorNext] = [grid.time(kLo - 1), grid.time(kLo)];
		ends.floorAt = ends.floor;
	}
	return ends;
}

/** Push the oldest sample of a piece: its start edge, or where the window
 *  cuts it, the grid point at or before the cut. A grid point before the
 *  piece's own coverage gives way to the coverage's start. Returns the `t0`
 *  bounds that keep it, inside the piece: past its end the window no longer
 *  reads it. */
function pushTail(
	p: Piece,
	range: Range,
	ends: Ends,
	at: (et: number) => TrailSample | null,
	out: TrailSample[]
): [number, number] {
	const push = (v: TrailSample | null) => {
		if (v && out[out.length - 1] !== v) out.push(v);
	};
	if (p.startEdge) {
		push(range.lo < range.hi ? at(range.lo) : null);
		return [-Infinity, Infinity];
	}
	const edge = p.cS + EDGE_MARGIN_S;
	const own = ends.floorAt >= edge;
	push(own ? at(ends.floorAt) : edge < range.hi ? at(edge) : null);
	const top = Math.min(ends.floorNext, p.tE);
	return own ? [ends.floor, top] : [p.cS, Math.min(top, range.hi)];
}

function sampleKepler(p: Piece, s: Sampling): PieceSamples {
	const { probe, mu } = p.record;
	const idx = p.i0;
	const sub = probe.subChunks[idx];
	const list: TrailSample[] = [];
	if (sub.method === PROBE_METHOD_CHEBYSHEV || sub.method === PROBE_METHOD_UNCOVERABLE) {
		return { list, next: Infinity, tail: [-Infinity, Infinity] };
	}
	const memo = s.memo.sub(probe, idx, mu);
	const at = (et: number) => evalAt(probe, idx, mu, memo, et);
	const n = keplerMeanMotion(sub, mu);
	const { e, m0 } = sub;
	const tA = probe.subStartEt[idx] + sub.tAnchorOffsetS;
	// A uniform grid in E keeps every chord's error under a·ΔE²/8, the
	// tolerance at periapsis. In a turning frame the path bends by at most
	// 2Ωv + 2Ω²r more, over steps of at most (1 + e)·ΔE/n.
	const eps =
		s.scale * epsAt(kmToScene(Math.max(sub.aKm * (1 - e), PERIAPSIS_FLOOR * sub.aKm)), s.floor);
	const a = kmToScene(sub.aKm);
	const bend = s.spin > 0 ? spinBend(s.spin, n * a * Math.sqrt((1 + e) / (1 - e)), a * (1 + e)) : 0;
	const perDE2 = a / 8 + (bend * ((1 + e) / n) ** 2) / 8;
	const count = Math.min(
		MAX_KEPLER_GRID,
		Math.max(16, pow2Ceil((2 * Math.PI) / Math.sqrt(eps / perDE2)))
	);
	const dE = (2 * Math.PI) / count;
	const grid: Grid = {
		time: (k) => {
			const E = k * dE;
			return tA + (E - e * Math.sin(E) - m0) / n;
		},
		guess: (t) => solveKepler(m0 + n * (t - tA), e) / dE
	};
	const range = rangeOf(p);
	if (endSample(p, range)) {
		const v = at(range.hi);
		if (v) list.push(v);
	}
	const g = sampleGrid(grid, range, at, s, eps, list);
	const tail = pushTail(p, range, g, at, list);
	return { list, next: g.next, tail };
}

/** Depth of the finest split of a Chebyshev sub-chunk. Node times are
 *  integers on this grid, so every path to a node computes the same time. */
const TREE_DEPTH = 22;
const TREE_SPAN = 2 ** TREE_DEPTH;
/** Scene units per km. */
const SCENE_PER_KM = kmToScene(1);

/** Bounds on a Chebyshev sub-chunk's curve from its coefficients, scene
 *  units: per segment the largest acceleration, and at each inner segment
 *  edge the velocity and position steps, summed from the start. An edge whose
 *  position step is over the tolerance there is a cut: the trail has a gap at
 *  it, and its steps are left out of the sums. */
interface CurveBounds {
	acc: Float64Array;
	/** Per segment the largest speed (per second) and distance from the
	 *  frame body. */
	vel: Float64Array;
	rad: Float64Array;
	/** `dv[b]`, `dp[b]`: steps at the edges before segment `b`, summed. */
	dv: Float64Array;
	dp: Float64Array;
	/** Cut edges as segment indices, ascending: the edge before segment `b`. */
	cuts: number[];
}

function curveBounds(sub: ChebyshevSub, start: number, end: number, floor: number): CurveBounds {
	const { coeffs, coeffsPerAxis: n, nSeg } = sub;
	const segDt = (end - start) / nSeg;
	const acc = new Float64Array(nSeg);
	const vel = new Float64Array(nSeg);
	const rad = new Float64Array(nSeg);
	const dv = new Float64Array(nSeg + 1);
	const dp = new Float64Array(nSeg + 1);
	const cuts: number[] = [];
	const lo = [0, 0, 0];
	const hi = [0, 0, 0];
	const vLo = [0, 0, 0];
	const vHi = [0, 0, 0];
	const vAbs = [0, 0, 0];
	const rAbs = [0, 0, 0];
	let prevHi: number[] | null = null;
	let prevVHi: number[] | null = null;
	for (let seg = 0; seg < nSeg; seg++) {
		let b = 0;
		for (let axis = 0; axis < 3; axis++) {
			lo[axis] = hi[axis] = vLo[axis] = vHi[axis] = vAbs[axis] = rAbs[axis] = 0;
		}
		for (let k = 0; k < n; k++) {
			let c2 = 0;
			for (let axis = 0; axis < 3; axis++) {
				const c = coeffs[seg * 3 * n + axis * n + k];
				c2 += c * c;
				// T_k(±1) = (±1)^k and T_k'(±1) = (±1)^(k+1)·k².
				hi[axis] += c;
				lo[axis] += k % 2 === 0 ? c : -c;
				vHi[axis] += k * k * c;
				vLo[axis] += (k % 2 === 0 ? -1 : 1) * k * k * c;
				vAbs[axis] += k * k * Math.abs(c);
				rAbs[axis] += Math.abs(c);
			}
			// Largest |T_k''| on [−1, 1]: k²(k² − 1)/3, at the ends.
			if (k >= 2) b += ((k * k * (k * k - 1)) / 3) * Math.sqrt(c2);
		}
		acc[seg] = (b * 4 * SCENE_PER_KM) / (segDt * segDt);
		vel[seg] = (Math.hypot(vAbs[0], vAbs[1], vAbs[2]) * 2 * SCENE_PER_KM) / segDt;
		rad[seg] = Math.hypot(rAbs[0], rAbs[1], rAbs[2]) * SCENE_PER_KM;
		dv[seg + 1] = dv[seg];
		dp[seg + 1] = dp[seg];
		if (prevHi && prevVHi) {
			const p = Math.hypot(lo[0] - prevHi[0], lo[1] - prevHi[1], lo[2] - prevHi[2]) * SCENE_PER_KM;
			if (p > epsAt(Math.hypot(lo[0], lo[1], lo[2]) * SCENE_PER_KM, floor)) {
				cuts.push(seg);
			} else {
				const v = Math.hypot(vLo[0] - prevVHi[0], vLo[1] - prevVHi[1], vLo[2] - prevVHi[2]);
				dv[seg] += (v * 2 * SCENE_PER_KM) / segDt;
				dp[seg] += p;
				dv[seg + 1] = dv[seg];
				dp[seg + 1] = dp[seg];
			}
		}
		prevHi = [...hi];
		prevVHi = [...vHi];
	}
	return { acc, vel, rad, dv, dp, cuts };
}

/**
 * Samples of one Chebyshev sub-chunk in `range`, newest first: the ends of
 * the leaves of a dyadic split in time. A node is a leaf when a bound on its
 * chord error, read from the coefficients, is within the tolerance at its
 * ends' distance from the frame body, or less where the camera is near. The
 * bound holds for any curve the coefficients make, so a spike between two
 * samples cannot be missed, and it is a function of the node alone, so the
 * leaves do not depend on the window. A cut edge inside a leaf is a gap,
 * with an edge sample on each side.
 */
function sampleTree(
	probe: Probe,
	idx: number,
	sub: ChebyshevSub,
	mu: number,
	range: Range,
	s: Sampling,
	out: TrailSample[],
	gaps: number[]
): Ends {
	const start = probe.subStartEt[idx];
	const end = probe.subEndEt[idx];
	const unit = (end - start) / TREE_SPAN;
	const segDt = (end - start) / sub.nSeg;
	const memo = s.memo.sub(probe, idx, mu);
	memo.bounds ??= curveBounds(sub, start, end, s.floor);
	const { acc, vel, rad, dv, dp, cuts } = memo.bounds;
	const tAt = (i: number) => (i === TREE_SPAN ? end : start + i * unit);
	const at = (i: number) => evalAt(probe, idx, mu, memo, tAt(i));
	const atEt = (et: number) => evalAt(probe, idx, mu, memo, et);
	const ends: Ends = { next: Infinity, floor: -Infinity, floorNext: Infinity, floorAt: -Infinity };
	const errorOf = (i0: number, span: number): number => {
		const key = i0 * 32 + Math.log2(span);
		const known = memoDev(memo, key);
		if (known !== undefined) return known;
		const dt = span * unit;
		const first = Math.min(sub.nSeg - 1, Math.floor((i0 * unit) / segDt));
		const last = Math.min(
			sub.nSeg - 1,
			Math.max(first, Math.ceil(((i0 + span) * unit) / segDt) - 1)
		);
		let a = 0;
		for (let seg = first; seg <= last; seg++) {
			a = Math.max(a, acc[seg] + (s.spin > 0 ? spinBend(s.spin, vel[seg], rad[seg]) : 0));
		}
		const err = (a * dt * dt) / 8 + ((dv[last] - dv[first]) * dt) / 4 + (dp[last] - dp[first]);
		memo.devs.set(key, err);
		return err;
	};
	/** Gaps at the cut edges in the leaf `[i0, i1)` inside the range, newest
	 *  first. True when one is on the leaf's start, where its own start sample
	 *  would be read in the fit after the cut. */
	const cutsIn = (i0: number, i1: number): boolean => {
		let onStart = false;
		for (let c = cuts.length - 1; c >= 0; c--) {
			// Tree position of the cut, a whole number only on a node boundary.
			const u = (cuts[c] * TREE_SPAN) / sub.nSeg;
			if (u >= i1 || u < i0) continue;
			const e = start + cuts[c] * segDt;
			// A head on the cut itself may read either fit: a gap either way.
			if (e <= range.lo || e > range.hi) continue;
			onStart ||= u === i0;
			const after = range.keep(e + EDGE_MARGIN_S) ? atEt(e + EDGE_MARGIN_S) : null;
			if (after) out.push(after);
			if (gaps[gaps.length - 1] !== out.length) gaps.push(out.length);
			const before = range.keep(e - EDGE_MARGIN_S) ? atEt(e - EDGE_MARGIN_S) : null;
			if (before) out.push(before);
		}
		return onStart;
	};
	const visit = (i0: number, span: number): void => {
		const t0 = tAt(i0);
		const t1 = tAt(i0 + span);
		// An empty range still has the leaf that holds it.
		const past = range.hi > range.lo ? t0 >= range.hi : t0 > range.hi;
		if (t1 <= range.lo || past || out.length >= MAX_TRAIL_SAMPLES) return;
		let leaf = span < 2;
		if (!leaf) {
			const err = errorOf(i0, span);
			const a = at(i0);
			const b = at(i0 + span);
			leaf = !a || !b || err <= s.scale * epsBetween(a, b, s.floor);
			if (leaf && a && b && s.camera) {
				leaf = nearEnough(s, err, cameraDistance(s, s.camera, a, b));
			}
		}
		if (!leaf) {
			visit(i0 + span / 2, span / 2);
			visit(i0, span / 2);
			return;
		}
		const head = t1 >= range.hi;
		if (head) ends.next = Math.min(ends.next, t1);
		// What a cut in an end's leaf draws turns on that end passing the cut
		// or one of its edge samples.
		let cutBefore = -Infinity;
		let lo = -Infinity;
		let hi = Infinity;
		for (const c of cuts) {
			const u = (c * TREE_SPAN) / sub.nSeg;
			if (u < i0 || u >= i0 + span) continue;
			const e = start + c * segDt;
			if (head && e > range.hi) ends.next = Math.min(ends.next, e);
			else if (head) {
				ends.nextFrom = Math.max(ends.nextFrom ?? -Infinity, e);
				if (e + EDGE_MARGIN_S >= range.hi) ends.next = Math.min(ends.next, e + EDGE_MARGIN_S);
			}
			if (e <= range.lo) {
				cutBefore = Math.max(cutBefore, e);
				lo = Math.max(lo, e);
			} else if (e - EDGE_MARGIN_S <= range.lo) {
				lo = Math.max(lo, e - EDGE_MARGIN_S);
				hi = Math.min(hi, e);
			} else hi = Math.min(hi, e - EDGE_MARGIN_S);
		}
		const onCut = cuts.length > 0 && cutsIn(i0, i0 + span);
		if (onCut) return;
		if (range.keep(t0)) {
			const a = at(i0);
			if (a) out.push(a);
		} else if (t0 <= range.lo) {
			// Past a cut the tail is read in the fit after it, as the samples
			// newer than it are.
			ends.floor = Math.max(t0, lo);
			ends.floorAt = cutBefore > -Infinity ? cutBefore + EDGE_MARGIN_S : t0;
			ends.floorNext = Math.min(t1, hi);
		}
	};
	visit(0, TREE_SPAN);
	return ends;
}

function sampleChebyshev(p: Piece, s: Sampling): PieceSamples {
	const { probe, mu } = p.record;
	const range = rangeOf(p);
	const list: TrailSample[] = [];
	const ends: Ends = { next: Infinity, floor: -Infinity, floorNext: Infinity, floorAt: -Infinity };
	if (endSample(p, range)) {
		const memo = s.memo.sub(probe, p.i1, mu);
		const v = evalAt(probe, p.i1, mu, memo, range.hi);
		if (v) list.push(v);
	}
	const subs = probe.subChunks;
	const gaps: number[] = [];
	for (let idx = p.i1; idx >= p.i0 && list.length < MAX_TRAIL_SAMPLES; idx--) {
		const sub = subs[idx];
		if (sub.method !== PROBE_METHOD_CHEBYSHEV) continue;
		const g = sampleTree(probe, idx, sub, mu, range, s, list, gaps);
		// A head on the start of its sub-chunk has its leaf in the one before.
		if (ends.next === Infinity) {
			ends.next = g.next;
			ends.nextFrom = g.nextFrom;
		}
		if (g.floor > -Infinity) {
			ends.floor = g.floor;
			ends.floorNext = g.floorNext;
			ends.floorAt = g.floorAt;
		}
		if (idx > p.i0) chebEdge(probe, idx, mu, range, s, list, gaps);
	}
	const memo = s.memo.sub(probe, p.i0, mu);
	const at = (et: number) => evalAt(probe, p.i0, mu, memo, et);
	const tail = pushTail(p, range, ends, at, list);
	return { list, next: ends.next, nextFrom: ends.nextFrom, tail, gaps };
}

/**
 * The edge where Chebyshev sub-chunk `idx` starts. Its fit and the one before
 * meet there to coefficient rounding; where they do not, the edge is a gap,
 * and each side takes an edge sample in its own fit.
 */
function chebEdge(
	probe: Probe,
	idx: number,
	mu: number,
	range: Range,
	s: Sampling,
	list: TrailSample[],
	gaps: number[]
): void {
	const edge = probe.subStartEt[idx];
	if (edge <= range.lo || edge >= range.hi) return;
	const newer = evalAt(probe, idx, mu, s.memo.sub(probe, idx, mu), edge);
	const olderMemo = s.memo.sub(probe, idx - 1, mu);
	const older = evalAt(probe, idx - 1, mu, olderMemo, edge);
	if (!newer || !older || distance(newer, older) <= epsBetween(newer, older, s.floor)) return;
	if (list[list.length - 1] === newer) list.pop();
	const after = evalAt(probe, idx, mu, s.memo.sub(probe, idx, mu), edge + EDGE_MARGIN_S);
	if (after) list.push(after);
	gaps.push(list.length);
	const before = evalAt(probe, idx - 1, mu, olderMemo, edge - EDGE_MARGIN_S);
	if (before) list.push(before);
}

/** A two-body hyperbola about the Sun through a state: position at a time,
 *  and the time and position at a hyperbolic anomaly. */
export interface Hyperbola {
	/** Hyperbolic anomaly at the inner cut. */
	hMin: number;
	timeAt: (h: number) => number;
	anomalyAt: (et: number) => number;
	kmAt: (h: number) => Vec3;
	/** Semi-major axis magnitude, km. */
	aKm: number;
}

/** The outbound hyperbola through `r`, `v` (km, km/s) at `et0`, cut at
 *  {@link ESCAPE_CONIC_MIN_KM}. Null when the state is not outbound on an open
 *  orbit beyond that distance. */
function hyperbolaThrough(r: Vec3, v: Vec3, et0: number, mu: number): Hyperbola | null {
	const rr = Math.hypot(...r);
	const v2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2];
	const energy = v2 / 2 - mu / rr;
	const rv = r[0] * v[0] + r[1] * v[1] + r[2] * v[2];
	if (!(mu > 0) || !(energy > 0) || !(rv > 0) || !(rr > ESCAPE_CONIC_MIN_KM)) return null;
	const a = mu / (2 * energy);
	const h: Vec3 = [r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2], r[0] * v[1] - r[1] * v[0]];
	const hn = Math.hypot(...h);
	// Eccentricity vector: (v × h)/μ − r/|r|.
	const ev: Vec3 = [
		(v[1] * h[2] - v[2] * h[1]) / mu - r[0] / rr,
		(v[2] * h[0] - v[0] * h[2]) / mu - r[1] / rr,
		(v[0] * h[1] - v[1] * h[0]) / mu - r[2] / rr
	];
	const e = Math.hypot(...ev);
	if (!(e > 1)) return null;
	const P: Vec3 = [ev[0] / e, ev[1] / e, ev[2] / e];
	const Q: Vec3 = [
		(h[1] * P[2] - h[2] * P[1]) / hn,
		(h[2] * P[0] - h[0] * P[2]) / hn,
		(h[0] * P[1] - h[1] * P[0]) / hn
	];
	const h0 = Math.acosh((1 + rr / a) / e);
	const hMin = Math.acosh((1 + ESCAPE_CONIC_MIN_KM / a) / e);
	const n = Math.sqrt(mu / (a * a * a));
	const m0 = e * Math.sinh(h0) - h0;
	const b = a * Math.sqrt(e * e - 1);
	return {
		hMin,
		aKm: a,
		timeAt: (H) => et0 + (e * Math.sinh(H) - H - m0) / n,
		anomalyAt: (et) => solveKeplerHyperbolic(m0 + n * (et - et0), e),
		kmAt: (H) => {
			const x = a * (e - Math.cosh(H));
			const y = b * Math.sinh(H);
			return [x * P[0] + y * Q[0], x * P[1] + y * Q[1], x * P[2] + y * Q[2]];
		}
	};
}

/** Most states an escape conic is anchored on in turn, and how far apart:
 *  one bad state (a fit ringing across a seam in its source) must not drop
 *  the conic. */
const CONIC_ANCHORS = 8;
const CONIC_ANCHOR_STEP_S = SECONDS_PER_DAY / 4;
/** How far the data a day past an anchor may lie off its hyperbola, as a
 *  share of its distance from the Sun: a two-body conic far out follows the
 *  path to well under this, the conic through a bad state misses by far
 *  more. */
const CONIC_CHECK_SHARE = 1e-6;

/** The outbound hyperbola an escape trail follows past its oldest data at
 *  `fromEt`: through the state there, or where that state's hyperbola is not
 *  one or misses the data a day on, through the first of the states a little
 *  newer whose hyperbola holds. A function of the data. */
export function conicAnchor(probe: Probe, mu: number, fromEt: number): Hyperbola | null {
	for (let k = 0; k < CONIC_ANCHORS; k++) {
		const t = fromEt + k * CONIC_ANCHOR_STEP_S;
		const i = findSubChunkIndex(probe, t);
		if (i < 0) break;
		const state = probeSubStateKm(probe, i, t, mu);
		if (!state) continue;
		const v = state.velocity.map((x) => x / SECONDS_PER_DAY) as Vec3;
		const hyp = hyperbolaThrough(state.position, v, t, mu);
		if (!hyp || !(hyp.anomalyAt(fromEt) > hyp.hMin)) continue;
		const tc = t + SECONDS_PER_DAY;
		const ic = findSubChunkIndex(probe, tc);
		const p = ic >= 0 ? probeSubPositionKm(probe, ic, tc, mu) : null;
		if (p) {
			const q = hyp.kmAt(hyp.anomalyAt(tc));
			const miss = Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]);
			if (!(miss <= CONIC_CHECK_SHARE * Math.hypot(...p))) continue;
		}
		return hyp;
	}
	return null;
}

/**
 * Samples of an escape trail older than its oldest data, newest first: the
 * Sun-centred hyperbola past sample `from`, in sub-chunk `idx` of `probe`
 * ({@link conicAnchor}). A fixed grid in hyperbolic anomaly, from the
 * hyperbola itself, keeps each chord within the tolerance at the inner cut; a
 * near camera halves it further. It ends at the inner cut itself, so it grows
 * from nothing as the oldest data passes the cut. Empty when no hyperbola
 * applies; `at` places the hyperbola at a date.
 */
function sampleEscapeConic(
	probe: Probe,
	idx: number,
	mu: number,
	from: TrailSample,
	s: Sampling
): { list: TrailSample[]; at: (et: number) => TrailSample | null } {
	const out: TrailSample[] = [];
	const memo = s.memo.conic(probe, idx, from.et, mu);
	if (memo.hyp === undefined) memo.hyp = conicAnchor(probe, mu, from.et);
	const hyp = memo.hyp;
	if (!hyp) return { list: out, at: () => null };
	const at = (et: number): TrailSample | null => {
		const hit = memoPoint(memo, et);
		if (hit) return hit;
		const H = hyp.anomalyAt(et);
		if (!Number.isFinite(H)) return null;
		const [x, y, z] = kmToScenePosition(hyp.kmAt(H));
		const p: TrailSample = { et, x, y, z };
		memo.pts.set(et, p);
		return p;
	};
	// Chord error ≤ (r + a)·ΔH²/8, at most the tolerance at the inner cut.
	const rMin = ESCAPE_CONIC_MIN_KM;
	const eps = s.scale * epsAt(kmToScene(rMin), s.floor);
	const dH = pow2Floor(Math.sqrt((8 * eps) / kmToScene(rMin + hyp.aKm)));
	const grid: Grid = {
		time: (k) => hyp.timeAt(k * dH),
		guess: (t) => hyp.anomalyAt(t) / dH
	};
	const lo = hyp.timeAt(hyp.hMin);
	const hi = from.et;
	const range: Range = { lo, hi, keep: (et) => et > lo && et < hi };
	sampleGrid(grid, range, at, s, eps, out);
	const tail = at(lo);
	if (tail) out.push(tail);
	return { list: out, at };
}

/** What the last window was built from, to tell whether it still holds. */
interface Built {
	frameKey: string;
	lagrange: boolean;
	/** The trail may escape: it is cut by length and may go on along the conic. */
	escapes: boolean;
	/** {@link TrailWindow.fullReach}. */
	fade: number;
	landedFromEt: number | undefined;
	floor: number;
	spin: number;
	records: FrameRecord[];
	mus: number[];
	/** Where the head's record stops answering below ({@link headFloor}). */
	headFloor: number;
	window: TrailWindow;
	/** The window holds for `tEnd` in `(t1Lo, t1Hi)`, at or after `t1From`,
	 *  and `t0` in `[t0Lo, t0Hi)`. */
	t1Lo: number;
	t1From: number;
	t1Hi: number;
	t0Lo: number;
	t0Hi: number;
	/** For a trail that may escape: the bound trail's length past the head's
	 *  own segment (NaN where sampling stopped at the escape length), the
	 *  length step its cut moves in, the cut, in those steps ({@link cutStep}),
	 *  and where the bound trail ends. */
	cutD: number;
	cutQ: number;
	cutAt: number;
	cutBound: number;
	/** Camera and tolerance it was built for, and how far that camera can
	 *  move before a refinement choice could change. */
	camera: Readonly<Vec3> | null;
	tolAngle: number;
	slack: number;
	/** For a window drawn turned by a Lagrange share other than its layout's
	 *  ({@link turnedFrame}): that share, the Sun–Earth line's longitude it
	 *  was built at, the most a sample's turn since its date can be, and the
	 *  farthest sample from the frame body. */
	turn: { share: number; lon: number; ageMax: number; rMax: number } | null;
	/** Tolerance step the window was sampled at, and the bounds within which
	 *  every finer step still overflows the budget. */
	k: number;
	over: Bounds | null;
}

/** The bounds a window holds within. */
type Bounds = Pick<Built, 't1Lo' | 't1From' | 't1Hi' | 't0Lo' | 't0Hi' | 'slack'>;

/** Where both `a` and `b` hold. */
function narrow(a: Bounds | null, b: Bounds): Bounds {
	if (!a) {
		const { t1Lo, t1From, t1Hi, t0Lo, t0Hi, slack } = b;
		return { t1Lo, t1From, t1Hi, t0Lo, t0Hi, slack };
	}
	return {
		t1Lo: Math.max(a.t1Lo, b.t1Lo),
		t1From: Math.max(a.t1From, b.t1From),
		t1Hi: Math.min(a.t1Hi, b.t1Hi),
		t0Lo: Math.max(a.t0Lo, b.t0Lo),
		t0Hi: Math.min(a.t0Hi, b.t0Hi),
		slack: Math.min(a.slack, b.slack)
	};
}

function sameRecords(built: Built, records: FrameRecord[]): boolean {
	if (built.records.length !== records.length) return false;
	for (let k = 0; k < records.length; k++) {
		if (built.records[k].probe !== records[k].probe || built.mus[k] !== records[k].mu) return false;
	}
	return true;
}

/** How a trail that may escape is cut: its escape share, the length an
 *  escape trail has (scene units), the step its cut moves in, and where
 *  the bound trail ends ({@link Reach.bound}). */
interface Cut {
	share: number;
	far: number;
	quantum: number;
	bound: number;
}

/**
 * Length kept past the head's segment `headSeg`, in steps of `cut.quantum`
 * and at least the length asked, from `data`, the bound trail's length past
 * that segment. Between that and the escape length by the escape share, so
 * the end moves continuously with the share. A hole counts as its chord, so
 * one coming into or out of the data does not move the end. The steps let a
 * window hold while the end moves less than the tolerance at the head.
 */
function cutStep(cut: Cut, data: number, headSeg: number): number {
	const asked = cut.far - headSeg;
	const rest = cut.share === 1 ? asked : (1 - cut.share) * data + cut.share * asked;
	return Math.ceil(rest / cut.quantum);
}

/** The head's segment in `w`: from the head to its first sample, unless a
 *  gap starts at the head. */
function headSegment(w: TrailWindow, head: Readonly<Vec3>): number {
	const first = w.samples[0];
	return first && w.gaps[0] !== 0
		? Math.hypot(first.x - head[0], first.y - head[1], first.z - head[2])
		: 0;
}

/** The camera of `req` makes every refinement choice `built` made, the
 *  drawing having moved by up to `moved` against it since. */
function sameRefinement(built: Built, req: TrailRequest, moved: number): boolean {
	const a = built.camera;
	const b = req.camera;
	if (!a || !b) return a === b;
	if (built.tolAngle !== req.tolAngle) return false;
	return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) + moved < built.slack;
}

/**
 * The frame the camera of a trail drawn turned by `share` of the Sun–Earth
 * line's turn since each sample's date is given in, as a sample frame: the
 * Sun–Earth one as of `lonNow` where the trail is laid out in it (`laid`),
 * else the samples' own.
 */
function turnedFrame(
	env: NonNullable<TrailRequest['envelope']>,
	share: number,
	laid: number,
	lonNow: number
): CameraFrame {
	return {
		id: `turned|${share}|${laid}|${lonNow}`,
		at(et, x, y, z) {
			const a = share * (lonNow - env.lon(et)) - laid * lonNow;
			const c = Math.cos(a);
			const s = Math.sin(a);
			return [x * c + z * s, y, -x * s + z * c];
		}
	};
}

function turnOf(
	env: NonNullable<TrailRequest['envelope']>,
	win: TrailWindow,
	share: number,
	lon: number
): NonNullable<Built['turn']> {
	let rMax = 0;
	for (const v of win.samples) rMax = Math.max(rMax, Math.hypot(v.x, v.y, v.z));
	const oldest = win.samples[win.samples.length - 1];
	const ageMax = oldest ? Math.abs(lon - env.lon(oldest.et)) : 0;
	return { share, lon, ageMax, rMax };
}

/** How far the drawing of `built` has moved against its camera's frame at
 *  `share` and longitude `lon`: its samples turn by the change of
 *  share·(lon − their date's) less the layout's own turn. */
function turnMove(built: Built | null, share: number, laid: number, lon: number): number {
	const t = built?.turn;
	if (!t) return share === laid ? 0 : Infinity;
	return (
		t.rMax * (Math.abs(share - t.share) * t.ageMax + Math.abs(share - laid) * Math.abs(lon - t.lon))
	);
}

/** The head's sub-chunk has positions to draw from. */
function drawable(head: FrameFix): boolean {
	return hasPositions(head.record.probe.subChunks[head.subIdx], head.record.mu);
}

/** Dates per chunk of the head's zone the escape test reads at. */
const GRID_POINTS = 8;
/** Most dates of that grid the escape share reads, newest first: two
 *  chunks, so a hole of up to a chunk in the data does not move it. */
const ESCAPE_DATES = 2 * GRID_POINTS;
/** Dates' weight the escape share is read over. */
const ESCAPE_WEIGHT = GRID_POINTS - 1;
/** Answering weight under which the rest of {@link ESCAPE_WEIGHT} counts as
 *  bound: one date is then no more than {@link ESCAPE_FROM} of the share. */
const ESCAPE_MIN_SEEN = 3.5;
/** Escape share (of the grid's weight unbound) where an escape trail starts
 *  to take over from a bound one, and where it has: a flyby, a burn or a seam
 *  in the data moves one date at most, a seventh, which starts nothing. */
const ESCAPE_FROM = 2 / 7;
const ESCAPE_TO = 5 / 7;
/** Escape grid steps the date may move between two windows for the last
 *  share answered to stand in for one that waits on a chunk; a move farther
 *  is a seek, across which the share may have changed. */
const ESCAPE_KEPT_MOVE = 2;
/** Dates per chunk of the head's zone the Lagrange envelope is read at: a
 *  flyby crosses it in a day or two, which a coarser grid would miss. */
const ENVELOPE_POINTS = 64;
/** Envelope grid steps a trail's Lagrange share is read over: the share of
 *  that time the data has the craft in the envelope ({@link turnShare}). Its
 *  dates lie within the last chunk of the head's zone and the next grid date,
 *  which the clock's window keeps. */
const LAGRANGE_RAMP_STEPS = 48;
/** How far before a date with no data in the frame the Lagrange share looks
 *  for data in another frame, seconds: a zone handover leaves a hole of a few
 *  days with no record in any frame. With the ramp it stays inside the
 *  clock's window of every zone (chunks of 28 days and more). */
const ELSEWHERE_S = 5 * SECONDS_PER_DAY;
/** Steps a fade between a partial and a full reach moves in, per unit. */
const FADE_STEPS = 16;

function fadeStep(x: number): number {
	return Math.round(x * FADE_STEPS) / FADE_STEPS;
}

/** Where the escape test reads: dates a chunk of the head's zone over
 *  {@link GRID_POINTS} apart, fixed in ET, the newest at or before `tEnd`.
 *  Returns the newest's index; date `j` is `(j + ½)·step`. */
function dateGrid(head: FrameFix, tEnd: number): { k: number; step: number } {
	const step = head.record.chunkS / GRID_POINTS;
	return { k: Math.floor(tEnd / step - 0.5), step };
}

/** An escape grid date whose answer is in a chunk still to come. */
const UNKNOWN = -2;

/**
 * Whether the craft is unbound from its frame body at the grid dates `k − j`,
 * newest first: 1 where the two-body energy is not negative, 0 where it is,
 * −1 where no record answers or the date is not read. Reads back until
 * {@link ESCAPE_WEIGHT} dates older than the newest have answered, at most
 * {@link ESCAPE_DATES}, which is all {@link shareUnbound} reads at any share
 * of the newest date's step. `read` tells a date no record answers whose
 * chunk is still to come: it is {@link UNKNOWN}, and nothing older is read.
 */
function unboundAt(
	records: readonly FrameRecord[],
	k: number,
	step: number,
	read: (zone: string | null, et: number) => boolean
): Int8Array {
	const out = new Int8Array(ESCAPE_DATES).fill(-1);
	let answered = 0;
	for (let j = 0; j < ESCAPE_DATES && answered < ESCAPE_WEIGHT; j++) {
		const et = (k - j + 0.5) * step;
		const fix = pickFrameFix(records, et);
		if (read(fix?.record.zone ?? null, et)) {
			out[j] = UNKNOWN;
			break;
		}
		if (!fix || !(fix.record.mu > 0)) continue;
		const state = probeSubStateKm(fix.record.probe, fix.subIdx, et, fix.record.mu);
		if (!state) continue;
		const v = Math.hypot(...state.velocity) / SECONDS_PER_DAY;
		out[j] = (v * v) / 2 >= fix.record.mu / Math.hypot(...state.position) ? 1 : 0;
		if (j > 0) answered++;
	}
	return out;
}

/**
 * The share of a Sun-frame trail that is an escape trail, `frac` of the way
 * from the newest grid date to the next, over the newest
 * {@link ESCAPE_WEIGHT} dates' weight the data answers at. The newest date's
 * weight grows from 0 as the date passes it and the oldest's falls to 0, so
 * the share moves continuously with the date, and a craft that leaves for
 * good goes from bound to escape over a few grid steps. A date with no data
 * is left out and the share reads past it, so a hole does not make an
 * escaping craft bound. While less than {@link ESCAPE_MIN_SEEN} answers (a
 * start of data, a hole longer than the dates read), the rest counts as
 * bound: one unbound date (a flyby, a burn or a seam) never starts an
 * escape, however few answer. NaN while a date it reads is {@link UNKNOWN}.
 */
export function shareUnbound(unbound: Int8Array, frac: number): number {
	const last = unbound.length - 1;
	let left = ESCAPE_WEIGHT;
	let up = 0;
	for (let j = 0; j <= last && left > 0; j++) {
		if (unbound[j] === UNKNOWN) return NaN;
		if (unbound[j] < 0) continue;
		const w = Math.min(left, j === 0 ? frac : j === last ? 1 - frac : 1);
		left -= w;
		if (unbound[j] === 1) up += w;
	}
	const share = up / Math.max(ESCAPE_WEIGHT - left, ESCAPE_MIN_SEEN);
	return Math.min(1, Math.max(0, (share - ESCAPE_FROM) / (ESCAPE_TO - ESCAPE_FROM)));
}

/** The probe's place at `et` by the placer's rule, or null. */
function placeAt(
	records: readonly FrameRecord[],
	et: number,
	fix = pickFrameFix(records, et)
): TrailSample | null {
	if (!fix) return null;
	const km = probeSubPositionKm(fix.record.probe, fix.subIdx, et, fix.record.mu);
	if (!km) return null;
	const [x, y, z] = kmToScenePosition(km);
	return { et, x, y, z };
}

/** Widen the range of `zone` in `into` to hold `[lo, hi]`. */
function widen(into: Map<string, [number, number]>, zone: string, lo: number, hi: number): void {
	const r = into.get(zone);
	if (!r) into.set(zone, [lo, hi]);
	else {
		r[0] = Math.min(r[0], lo);
		r[1] = Math.max(r[1], hi);
	}
}

/** Widen the ranges of `into` to hold those of `from`. */
function widenAll(
	into: Map<string, [number, number]>,
	from: ReadonlyMap<string, readonly [number, number]>
): void {
	for (const [z, [lo, hi]] of from) widen(into, z, lo, hi);
}

/** Whether the lists answer alike: the store rebuilds its records whenever
 *  any chunk loads, though most of what it hands out is unchanged. */
function sameHeld(a: readonly FrameRecord[], b: readonly FrameRecord[]): boolean {
	if (a === b) return true;
	if (a.length !== b.length) return false;
	for (let k = 0; k < a.length; k++) {
		const x = a[k];
		const y = b[k];
		if (
			x.probe !== y.probe ||
			x.rank !== y.rank ||
			x.mu !== y.mu ||
			x.fromEt !== y.fromEt ||
			x.toEt !== y.toEt
		) {
			return false;
		}
	}
	return true;
}

function sameList<T>(a: readonly T[], b: readonly T[]): boolean {
	if (a.length !== b.length) return false;
	for (let k = 0; k < a.length; k++) if (a[k] !== b[k]) return false;
	return true;
}

const NO_READS: ReadonlyMap<string, readonly [number, number]> = new Map();

/** Share of the chord tolerance a tip's place may lag the date's. */
const TIP_LAG_SHARE = 0.25;
/** Longest step of a tip's date grid, seconds: the drawn end stays within
 *  minutes of the window's start, however far the camera. */
const TIP_STEP_MAX_S = 256;

/**
 * The step of the grid a tip's date lies on, a power of two seconds, or 0
 * for none: the oldest segment, from `last` to `newer` (dated `newerEt`),
 * crossed at its mean speed moves less than {@link TIP_LAG_SHARE} of the
 * chord tolerance a step, seen from the camera at no more than the least
 * distance it can have from any point of the segment in any frame: the tip
 * may pass the camera anywhere along it.
 */
function tipQuantum(
	last: TrailSample,
	newer: TrailSample | Readonly<Vec3>,
	newerEt: number,
	req: TrailRequest
): number {
	const cam = req.camera;
	if (!cam || !(req.tolAngle > 0)) return 0;
	const [nx, ny, nz] = 'et' in newer ? [newer.x, newer.y, newer.z] : newer;
	const dx = nx - last.x;
	const dy = ny - last.y;
	const dz = nz - last.z;
	const len2 = dx * dx + dy * dy + dz * dz;
	const speed = Math.sqrt(len2) / (newerEt - last.et);
	// The segment's radii run from its point nearest the frame centre to its
	// farther end.
	const u = len2 > 0 ? -(last.x * dx + last.y * dy + last.z * dz) / len2 : 0;
	const s = Math.min(1, Math.max(0, u));
	const rMin = Math.hypot(last.x + s * dx, last.y + s * dy, last.z + s * dz);
	const rMax = Math.max(Math.hypot(last.x, last.y, last.z), Math.hypot(nx, ny, nz));
	const rCam = Math.hypot(...cam);
	const far = Math.max(0, rMin - rCam, rCam - rMax);
	const dt = (TIP_LAG_SHARE * req.tolAngle * far) / speed;
	if (!(dt >= 1 / 1024)) return 0;
	return 2 ** Math.min(Math.floor(Math.log2(dt)), Math.log2(TIP_STEP_MAX_S));
}

/**
 * The trail of one probe. Nothing it holds changes what it draws: it keeps
 * the samples of its last window for the next one to read again, and the
 * bounds over which that window stays the same.
 */
export class ProbeTrail {
	private readonly memo = new SampleMemo();
	private built: Built | null = null;
	private walked: Walked | null = null;
	/** For a trail part way between a Lagrange one and its own: the walk in
	 *  the other frame, Lagrange or inertial. */
	private walkedOther: Walked | null = null;
	/** {@link turnShare} of the last window. */
	private share = 0;
	/** The last escape test: its grid index, records, answers, and the ET
	 *  range read per zone. */
	private escaped: {
		k: number;
		records: readonly FrameRecord[];
		unbound: Int8Array;
		zones: Map<string, [number, number]>;
	} | null = null;
	/** The last escape share answered, its grid date, and the date of the
	 *  last window it answered or stood in for. */
	private escapeKept: { k: number; step: number; share: number; tEnd: number } | null = null;
	/** The Lagrange share's reads ({@link insideShare}), on the head zone's
	 *  envelope grid step, kept while the held records are. */
	private envelope: {
		records: readonly FrameRecord[];
		step: number;
		/** Per grid date: 1 in the envelope, 0 outside, −1 no data. */
		inside: Map<number, number>;
		/** Per grid step whose two dates count apart: where the count changes,
		 *  between which counts. */
		cross: Map<number, { from: number; to: number; at: number }>;
		/** ET range read per zone, per grid date and the step after it. */
		reads: Map<number, Map<string, [number, number]>>;
		/** Per grid date, the Lagrange reach from there and what it read
		 *  ({@link slowLagrangeReach}), for one grid step and walk frame. */
		lag: Map<number, { t0: number; read: Map<string, [number, number]> }>;
		lagStep: number;
		lagFrame: string | undefined;
		/** Grid dates with no data in the frame, whose answer reads the other
		 *  zones, and the store version they were read at. */
		away: Set<number>;
		awayAt: number;
		/** As of grid index `k`: what each date of the ramp counts as, the time
		 *  inside over its whole steps, the share where every date counts alike
		 *  (else NaN), and what it all read. */
		k: number;
		fill: Map<number, number>;
		full: number;
		steady: number;
		zones: Map<string, [number, number]>;
	} | null = null;
	/** {@link tip} of the last window, and the last one read with the oldest
	 *  sample it was read for: a paused clock asks again. */
	private tipAt: TrailSample | null = null;
	private tipMemo: {
		from: TrailSample;
		fix: FrameFix | null;
		at: TrailSample | null;
	} | null = null;
	/** When the trail was last hidden, ms; undefined while shown. */
	private hiddenSince: number | undefined;
	/** Store version the last window was asked at; NaN before one is. */
	private seenVersion = NaN;

	constructor(
		readonly probeId: string,
		private readonly store: ProbeStore
	) {}

	private readonly pendingAt = (zones: readonly string[], et: number): readonly PendingChunk[] =>
		this.store.pendingAt(zones, et);

	/** The trail at `req.jd`, or null when there is nothing to draw. */
	window(req: TrailRequest): TrailWindow | null {
		const win = this.build(req);
		this.seenVersion = this.store.version;
		return win;
	}

	/** A shown trail has not read the chunks that came or went since its last
	 *  window: what it holds may change on the next one, which a frame that
	 *  waits for its data waits for. */
	awaiting(): boolean {
		const seen = this.seenVersion;
		return this.hiddenSince === undefined && !Number.isNaN(seen) && seen !== this.store.version;
	}

	/**
	 * How much of the turn into the frame co-rotating with the Sun–Earth line
	 * the last window is drawn with: each sample turned by this share of the
	 * line's turn since its date. 1 for a Lagrange trail, 0 for any other,
	 * and between them the share of the last {@link LAGRANGE_RAMP_STEPS} envelope
	 * grid steps (22.5 d about Earth) the data has the craft in the envelope,
	 * so crossing it turns the drawing with the date, never in a frame.
	 */
	turnShare(): number {
		return this.share;
	}

	/** The place on the path where the last window's oldest end falls inside
	 *  its oldest drawn segment, drawn there in place of its oldest sample;
	 *  null where that sample is the end. It moves with the date while the
	 *  window holds. */
	tip(): TrailSample | null {
		return this.tipAt;
	}

	/** No window was asked for (the craft has no place): none is awaited. */
	unasked(): void {
		this.seenVersion = NaN;
	}

	private build(req: TrailRequest): TrailWindow | null {
		this.shown();
		this.share = 0;
		this.tipAt = null;
		const t1 = jdToEt(req.jd);
		const landed = req.landedFromEt;
		const tEnd = landed === undefined ? t1 : Math.min(t1, landed);
		const fixEt = landed === undefined ? tEnd : tEnd - STEP_BACK_S;
		const head = this.store.probeInFrame(this.probeId, fixEt, req.frameKey);
		if (!head || !drawable(head)) return this.clear();
		// A craft deep inside its frame body that has not landed is broken data.
		const inside =
			Math.hypot(...req.head) < Math.max(INSIDE_SHARE * req.frameRadius, INSIDE_MIN_SCENE);
		if (landed === undefined && inside) return this.clear();
		// One chunk of the head's zone, which the clock's window keeps, or the
		// Lagrange span. What the window reads past the clock's chunks (a
		// Lagrange span, a leg past a hole up to a quarter span further back)
		// the trail holds.
		const lagrangeSpan = LAGRANGE_TRAIL_SPAN_DAYS * SECONDS_PER_DAY;
		const own = req.lagrange ? lagrangeSpan : head.record.chunkS;
		// A leg past a hole is read past the limit, up to a share of the span.
		const legSpan = own * LEG_SHARE;
		const records = this.store.framedRecords(
			this.probeId,
			req.frameKey,
			tEnd - own - legSpan,
			tEnd
		);
		// A craft that crosses the Lagrange envelope goes from one trail to the
		// other with its Lagrange share, in its drawing, reach and fade, so the
		// handover moves with the date and is the same entering and leaving.
		// The Lagrange reach is cut to the share's part of its span: seen from
		// the Sun–Earth frame, a path that barely turns (a departure) closes a
		// revolution across itself in moments. Not once landed: that trail is
		// the last day of flight, whatever the flight was.
		const env = landed === undefined ? req.envelope : undefined;
		const share = env
			? this.insideShare(head, tEnd, env.inside, req.frameKey)
			: req.lagrange
				? 1
				: 0;
		let fade = env ? fadeStep(share) : share;
		let otherT0 = NaN;
		let otherRecords: FrameRecord[] | null = null;
		let otherZones: ReadonlyMap<string, readonly [number, number]> | null = null;
		if (env && (req.lagrange ? share < 1 : share > 0)) {
			const span = req.lagrange ? head.record.chunkS : lagrangeSpan;
			const frame = req.lagrange ? undefined : env.frame;
			const leg = span * LEG_SHARE;
			otherRecords = this.store.framedRecords(this.probeId, req.frameKey, tEnd - span - leg, tEnd);
			const version = this.store.version;
			if (!this.walkedOther?.holds(head, otherRecords, frame, tEnd, leg, version)) {
				// Where the flag flips, the two walks swap roles.
				if (this.walked?.holds(head, otherRecords, frame, tEnd, leg, version)) {
					[this.walked, this.walkedOther] = [this.walkedOther, this.walked];
				} else {
					const zones = this.store.frameZones(req.frameKey, head.record.zone);
					this.walkedOther = new Walked(
						head,
						otherRecords,
						frame,
						tEnd,
						zones,
						leg,
						this.pendingAt,
						version
					);
				}
			}
			const other = reachOf(this.walkedOther, tEnd, tEnd - span, false);
			otherT0 = other.t0;
			otherZones = other.zones;
		} else this.walkedOther = null;
		if (!env) this.envelope = null;
		let limit = tEnd - own;
		if (landed !== undefined) limit = Math.max(limit, t1 - LANDED_TRAIL_DAYS * SECONDS_PER_DAY);
		if (!(limit < tEnd)) return this.clear();
		const sunFrame = !req.lagrange && req.frameKey === SUN_ID;
		const escape = sunFrame ? this.escapeShare(head, tEnd, req.frameKey) : 0;
		if (Number.isNaN(escape)) {
			// Bound or escaping is not known until a chunk on its way lands:
			// nothing is drawn rather than a trail of a rule the data may not have.
			this.built = null;
			this.store.holdTrail(this.probeId, this.escaped!.zones);
			return null;
		}
		if (escape > 0) fade = fadeStep(escape);
		// A Lagrange trail's revolution is the one it is drawn with: a halo
		// circles the Sun–Earth line and never sweeps a turn about Earth in its
		// span, while the loops it left on do.
		const frame = req.lagrange ? req.toCameraFrame : undefined;
		if (!this.walked?.holds(head, records, frame, tEnd, legSpan, this.store.version)) {
			const zones = this.store.frameZones(req.frameKey, head.record.zone);
			this.walked = new Walked(
				head,
				records,
				frame,
				tEnd,
				zones,
				legSpan,
				this.pendingAt,
				this.store.version
			);
		}
		const reach = reachOf(this.walked, tEnd, limit, escape > 0);
		if (reach.closed && tEnd - reach.t0 < MIN_PERIOD_S) return this.clear();
		let t0 = reach.t0;
		let slowZones: ReadonlyMap<string, readonly [number, number]> | null = null;
		if (!Number.isNaN(otherT0)) {
			const [own0, lag0] = req.lagrange ? [otherT0, reach.t0] : [reach.t0, otherT0];
			const slow = this.slowLagrangeReach(
				req.lagrange ? this.walked : this.walkedOther!,
				head,
				lag0,
				tEnd
			);
			slowZones = slow.zones;
			t0 = own0 + share * (Math.max(slow.t0, tEnd - lagrangeSpan * share) - own0);
		} else if (req.lagrange && env) {
			// All the way in, the trail ends where the blend does at a share of 1,
			// so reaching or leaving it moves nothing.
			const slow = this.slowLagrangeReach(this.walked, head, reach.t0, tEnd);
			slowZones = slow.zones;
			t0 = Math.max(slow.t0, tEnd - lagrangeSpan);
		}
		// The escape and envelope answers and the other trail's reach are part
		// of what the window reads.
		if (sunFrame) widenAll(reach.zones, this.escaped!.zones);
		if (env) widenAll(reach.zones, this.envelope!.zones);
		if (otherZones) widenAll(reach.zones, otherZones);
		if (slowZones) widenAll(reach.zones, slowZones);
		// What the window draws comes from the records over all it reaches.
		const drawn = t0 < limit && otherRecords ? otherRecords : records;
		this.store.holdTrail(this.probeId, reach.zones);
		const floor = req.frameRadius;
		// A trail turning with the Sun–Earth line bends its straight legs.
		const spin = Math.max(req.spin ?? 0, env && share > 0 ? env.spin : 0);
		if (this.memo.floor !== floor || this.memo.spin !== spin) {
			this.memo.clear();
			this.memo.floor = floor;
			this.memo.spin = spin;
		}
		const cut: Cut | null =
			escape > 0
				? {
						share: escape,
						far: ESCAPE_TRAIL_SUN_SHARE * Math.hypot(...req.head),
						quantum: epsAt(Math.hypot(...req.head), floor),
						bound: reach.bound
					}
				: null;
		const floorAt = headFloor(drawn, head, tEnd);
		const b = this.built;
		// Turned by the share against the frame it is laid out in, the drawing
		// moves against the camera as the share and the date do.
		const laid = req.lagrange ? 1 : 0;
		const lonNow = env && (share !== laid || b?.turn) ? env.lon(t1) : NaN;
		const same =
			b !== null &&
			b.frameKey === req.frameKey &&
			b.lagrange === req.lagrange &&
			b.escapes === (cut !== null) &&
			b.fade === fade &&
			b.landedFromEt === landed &&
			b.floor === floor &&
			b.spin === spin &&
			sameRefinement(b, req, turnMove(b, share, laid, lonNow)) &&
			sameRecords(b, drawn) &&
			b.headFloor === floorAt;
		if (
			same &&
			tEnd > b.t1Lo &&
			tEnd >= b.t1From &&
			tEnd < b.t1Hi &&
			t0 >= b.t0Lo &&
			t0 < b.t0Hi &&
			(!cut ||
				(cut.quantum === b.cutQ &&
					Object.is(cut.bound, b.cutBound) &&
					cutStep(cut, b.cutD, headSegment(b.window, req.head)) === b.cutAt))
		) {
			this.share = share;
			this.tipAt = this.tipOf(b.window, t0, tEnd, drawn, cut, req);
			return b.window;
		}
		const walk = walkPieces(drawn, head, t0, tEnd, landed !== undefined);
		const camera = req.camera && ([...req.camera] as Vec3);
		const toCameraFrame =
			env && share !== laid ? turnedFrame(env, share, laid, lonNow) : req.toCameraFrame;
		// The far trail spends the budget more often than the close-up: the
		// base coarsens first. A fresh build picks the finest tolerance that
		// fits. A finer one that overflowed still does while its samples stay
		// in the window, so a rebuild starts where the last one ended.
		const over = same && b.over && tEnd > b.over.t1Lo && t0 < b.over.t0Hi ? b.over : null;
		let overflow: Bounds | null = over;
		let built: ReturnType<ProbeTrail['sample']> & { slack: number };
		let k = over ? b!.k : 0;
		for (; ; k++) {
			const viewScale = 4 ** Math.max(0, k - TOL_STEPS);
			const sampling: Sampling = {
				memo: this.memo,
				camera,
				toCameraFrame,
				tolAngle: req.tolAngle * viewScale,
				scale: 4 ** Math.min(k, TOL_STEPS),
				viewScale,
				floor,
				spin,
				slack: Infinity
			};
			const got = this.sample(req, walk, drawn, sampling, cut, fade);
			const samples = got.window.samples;
			// A cut from data the budget did not reach would follow the budget.
			const fits = samples.length < MAX_TRAIL_SAMPLES && !(cut && got.truncated);
			if (fits || k >= 2 * TOL_STEPS) {
				built = { ...got, slack: sampling.slack };
				break;
			}
			overflow = narrow(overflow, {
				t1Lo: samples[0].et,
				t1From: -Infinity,
				t1Hi: Infinity,
				t0Lo: -Infinity,
				t0Hi: got.truncated ? got.sampledTo : samples[samples.length - 1].et,
				slack: sampling.slack
			});
		}
		const bounds = narrow(overflow, built);
		this.memo.flip();
		this.share = share;
		this.built = {
			frameKey: req.frameKey,
			lagrange: req.lagrange,
			escapes: cut !== null,
			fade,
			landedFromEt: landed,
			floor,
			spin,
			records: drawn,
			mus: drawn.map((r) => r.mu),
			headFloor: floorAt,
			window: built.window,
			...bounds,
			t1Hi: Math.min(bounds.t1Hi, this.takeover(drawn, head, tEnd)),
			cutD: built.cutD,
			cutQ: cut?.quantum ?? NaN,
			cutAt: built.cutAt,
			cutBound: cut?.bound ?? NaN,
			camera,
			tolAngle: req.tolAngle,
			turn: env && share !== laid ? turnOf(env, built.window, share, lonNow) : null,
			k,
			over: overflow
		};
		this.tipAt = this.tipOf(built.window, t0, tEnd, drawn, cut, req);
		return built.window;
	}

	/**
	 * Where the window's oldest end falls inside its oldest drawn segment, the
	 * place on the path at `t0`: the end then moves with the date, where the
	 * oldest sample (the start of the leaf that holds `t0`) moves a leaf at a
	 * time, a whole sub-chunk on a straight approach. Null where that sample
	 * is the end: a cut by length, a window cut by count, a data start. Its
	 * date steps on a grid fine enough that the place moves less than
	 * {@link TIP_LAG_SHARE} of the chord tolerance a step, so most frames
	 * keep the last one: one position read and one upload less a trail, and
	 * the same tip fresh or played.
	 */
	private tipOf(
		win: TrailWindow,
		t0: number,
		tEnd: number,
		records: FrameRecord[],
		cut: Cut | null,
		req: TrailRequest
	): TrailSample | null {
		const n = win.samples.length;
		if (cut || n === 0 || win.gaps.includes(n - 1)) return null;
		const last = win.samples[n - 1];
		const newer = n > 1 ? win.samples[n - 2] : null;
		const newerEt = newer ? newer.et : tEnd;
		if (!(t0 > last.et && t0 < newerEt)) return null;
		const q = tipQuantum(last, newer ?? req.head, newerEt, req);
		const et = q > 0 ? Math.floor(t0 / q) * q : t0;
		if (!(et > last.et)) return null;
		let memo = this.tipMemo;
		if (memo?.from !== last) memo = this.tipMemo = { from: last, fix: null, at: null };
		if (memo.at?.et === et) return memo.at;
		// The oldest segment mostly lies in one sub-chunk of one record.
		let fix = memo.fix;
		const p = fix?.record.probe;
		if (!fix || !(et >= p!.subStartEt[fix.subIdx] && et < p!.subEndEt[fix.subIdx])) {
			fix = memo.fix = pickFrameFix(records, et);
		}
		const km = fix && probeSubPositionKm(fix.record.probe, fix.subIdx, et, fix.record.mu);
		if (!km) return (memo.at = null);
		const [x, y, z] = kmToScenePosition(km);
		return (memo.at = { et, x, y, z });
	}

	/**
	 * The Lagrange reach, rising no faster than about ten times the date. Near
	 * Earth the Sun–Earth frame sweeps a turn in hours, so the reach itself
	 * closes a month in minutes on a perigee pass, which the trail would show
	 * as a month gone in as long. Read at the envelope grid's dates in the
	 * ramp, so it is a function of the data, kept with the envelope's answers;
	 * at that rate a date leaving the ramp is never the lowest.
	 */
	private slowLagrangeReach(
		walked: Walked,
		head: FrameFix,
		lag0: number,
		tEnd: number
	): { t0: number; zones: ReadonlyMap<string, readonly [number, number]> } {
		const span = LAGRANGE_TRAIL_SPAN_DAYS * SECONDS_PER_DAY;
		// A reach at its span already is the lowest: no date's term is under it.
		// One cut by a chunk still to come is not the data's, and nothing older
		// is read until it lands.
		if (!(lag0 > tEnd - span) || walked.waits) return { t0: lag0, zones: NO_READS };
		const step = head.record.chunkS / ENVELOPE_POINTS;
		const k = Math.floor(tEnd / step - 0.5);
		const rise = 1 + span / (LAGRANGE_RAMP_STEPS * step);
		const env = this.envelope!;
		if (env.lagStep !== step || env.lagFrame !== walked.frame?.id) {
			env.lag.clear();
			env.lagStep = step;
			env.lagFrame = walked.frame?.id;
		}
		for (const j of env.lag.keys()) if (j <= k - LAGRANGE_RAMP_STEPS) env.lag.delete(j);
		const zones = new Map<string, [number, number]>();
		let t0 = lag0;
		for (let j = k; j > k - LAGRANGE_RAMP_STEPS; j--) {
			const at = (j + 0.5) * step;
			const age = tEnd - at;
			// No reach is older than its span.
			if (at - span + rise * age >= t0) continue;
			let got = env.lag.get(j);
			if (!got) {
				const read = new Map<string, [number, number]>();
				const r = sweepBack(walked, at, at - span, false, (z, lo, hi) => {
					for (const f of z === null ? walked.frameZones : [z]) widen(read, f, lo, hi);
				});
				got = { t0: r.t0, read };
				// A reach that met a chunk still to come is not the data's.
				if (!walked.waits) env.lag.set(j, got);
			}
			widenAll(zones, got.read);
			t0 = Math.min(t0, got.t0 + rise * age);
		}
		return { t0, zones };
	}

	/** {@link shareUnbound} at `tEnd`; the grid's answers are kept while its
	 *  index and records are, and none waits for a chunk. While a date it
	 *  reads waits for one, the last share answered within the dates it reads
	 *  stands in for as long as the date moves on from it without a seek:
	 *  played backward, the date before the clock's window is read long
	 *  before that chunk is in, while across a seek the craft may be bound
	 *  where it escaped. NaN with none. */
	private escapeShare(head: FrameFix, tEnd: number, frameKey: string): number {
		const { k, step } = dateGrid(head, tEnd);
		const frac = (tEnd - (k + 0.5) * step) / step;
		const share = this.unboundShare(head, k, step, frac, frameKey);
		const kept = this.escapeKept;
		if (!Number.isNaN(share)) {
			if (!kept) this.escapeKept = { k, step, share, tEnd };
			else {
				kept.k = k;
				kept.step = step;
				kept.share = share;
				kept.tEnd = tEnd;
			}
			return share;
		}
		if (
			kept?.step === step &&
			Math.abs(kept.k - k) < ESCAPE_DATES &&
			Math.abs(tEnd - kept.tEnd) <= ESCAPE_KEPT_MOVE * step
		) {
			kept.tEnd = tEnd;
			return kept.share;
		}
		this.escapeKept = null;
		return NaN;
	}

	private unboundShare(
		head: FrameFix,
		k: number,
		step: number,
		frac: number,
		frameKey: string
	): number {
		// Every held record: the share reads past the window's span across a
		// hole.
		const records = this.store.framedHeld(this.probeId, frameKey);
		const last = this.escaped;
		if (
			last &&
			last.k === k &&
			sameHeld(last.records, records) &&
			!last.unbound.includes(UNKNOWN)
		) {
			return shareUnbound(last.unbound, frac);
		}
		const zones = new Map<string, [number, number]>();
		// A zone not held yet may answer a date no held record does, except
		// before every record: only the oldest one's zone continues there, and
		// the others would load chunks of a craft that did not exist.
		let first: FrameRecord | undefined;
		let firstEt = Infinity;
		for (const r of records) {
			const from = Math.max(r.fromEt, r.probe.subStartEt[0] ?? Infinity);
			if (from < firstEt) [first, firstEt] = [r, from];
		}
		const frameZones = [
			...new Set([
				...this.store.frameZones(frameKey, head.record.zone),
				...records.map((r) => r.zone)
			])
		];
		// A date whose chunk is still to come is unknown, not a date with no
		// data: its zone is held, no other, and nothing older is read.
		const unbound = unboundAt(records, k, step, (zone, et) => {
			if (zone !== null) {
				widen(zones, zone, et, et);
				return false;
			}
			const may = first && et < firstEt ? [first.zone] : frameZones;
			const waiting = this.store.pendingAt(may, et).map((c) => c.zone);
			for (const z of waiting.length > 0 ? waiting : may) widen(zones, z, et, et);
			return waiting.length > 0;
		});
		this.escaped = { k, records, unbound, zones };
		return shareUnbound(unbound, frac);
	}

	/**
	 * The Lagrange share at `tEnd`: the share of the last
	 * {@link LAGRANGE_RAMP_STEPS} steps of a grid of {@link ENVELOPE_POINTS}
	 * dates a chunk, fixed in ET, that the data has the craft in the envelope.
	 * It moves no faster than the date, so a crossing re-crossed within the
	 * ramp moves it a little and back instead of jumping. A stretch with no
	 * data counts as the data that ends it, so a hole does not take a halo
	 * craft out of the envelope. The grid's next date, which the clock's
	 * window holds, bounds the newest step.
	 */
	private insideShare(
		head: FrameFix,
		tEnd: number,
		inside: NonNullable<TrailRequest['envelope']>['inside'],
		frameKey: string
	): number {
		const step = head.record.chunkS / ENVELOPE_POINTS;
		const k = Math.floor(tEnd / step - 0.5);
		const oldest = k - LAGRANGE_RAMP_STEPS;
		const at = (j: number) => (j + 0.5) * step;
		// Every held record: the answer at a date is the same from any list that
		// holds the records covering it, and this one is kept while they hold.
		const records = this.store.framedHeld(this.probeId, frameKey);
		let env = this.envelope;
		if (!env || env.step !== step || !sameHeld(env.records, records)) {
			env = this.envelope = {
				records,
				step,
				inside: new Map(),
				cross: new Map(),
				reads: new Map(),
				away: new Set(),
				awayAt: NaN,
				lag: new Map(),
				lagStep: NaN,
				lagFrame: undefined,
				k: NaN,
				fill: new Map(),
				full: 0,
				steady: NaN,
				zones: new Map()
			};
		}
		// What the other zones hold may have changed under the frame's records.
		if (env.away.size > 0 && env.awayAt !== this.store.version) {
			for (const j of env.away) {
				env.inside.delete(j);
				env.reads.delete(j);
				env.cross.delete(j);
				env.cross.delete(j - 1);
			}
			env.away.clear();
			env.k = NaN;
		}
		if (env.k === k && !Number.isNaN(env.steady)) return env.steady;
		const { fill, cross } = env;
		const dur = (j: number, lo: number, hi: number): number => {
			const a = fill.get(j)!;
			if (a === fill.get(j + 1)) return a ? hi - lo : 0;
			const c = cross.get(j)!.at;
			return a ? Math.max(0, Math.min(hi, c) - lo) : Math.max(0, hi - Math.max(lo, c));
		};
		if (env.k !== k) {
			for (const m of [env.inside, cross, env.reads, fill]) {
				for (const j of m.keys()) if (j < oldest) m.delete(j);
			}
			for (const j of env.away) if (j < oldest) env.away.delete(j);
			// A date no held record answers may be answered once another zone's
			// chunk is in.
			const frameZones = [
				...new Set([
					...this.store.frameZones(frameKey, head.record.zone),
					...records.map((r) => r.zone)
				])
			];
			const stateAt = (et: number, read: Map<string, [number, number]>, j: number): number => {
				const fix = pickFrameFix(records, et);
				if (!fix) {
					for (const z of frameZones) widen(read, z, et, et);
					env!.away.add(j);
					env!.awayAt = this.store.version;
					// A craft with data elsewhere and none in the frame over the days
					// before is arriving, outside: a flyby whose data in the frame
					// starts in the envelope came from elsewhere. A hole counts as the
					// data that ends it, as does a date whose chunk is still to come.
					if (this.store.pendingAt(frameZones, et).length > 0) return -1;
					let inFrame = -Infinity;
					for (const r of records) inFrame = Math.max(inFrame, coverageEndBefore(r, et));
					if (inFrame >= et - ELSEWHERE_S) return -1;
					const away = this.store.lastElsewhere(this.probeId, frameKey, et - ELSEWHERE_S, et);
					if (!away) return -1;
					widen(read, away.zone, et - ELSEWHERE_S, et);
					return 0;
				}
				widen(read, fix.record.zone, et, et);
				const p = placeAt(records, et, fix);
				return p ? (inside(et, p.x, p.y, p.z) ? 1 : 0) : -1;
			};
			const readsOf = (j: number) => {
				let read = env!.reads.get(j);
				if (!read) env!.reads.set(j, (read = new Map()));
				return read;
			};
			for (let j = oldest; j <= k + 1; j++) {
				if (!env.inside.has(j)) env.inside.set(j, stateAt(at(j), readsOf(j), j));
			}
			// Past the newest date with data, the count is that date's.
			let last = 0;
			for (let j = k + 1; j >= oldest; j--) {
				const v = env.inside.get(j)!;
				if (v >= 0) {
					last = v;
					break;
				}
			}
			for (let j = k + 1; j >= oldest; j--) {
				const v = env.inside.get(j)!;
				if (v >= 0) last = v;
				fill.set(j, last);
			}
			for (let j = oldest; j <= k; j++) {
				const a = fill.get(j)!;
				const b = fill.get(j + 1)!;
				const had = cross.get(j);
				if (a === b || (had && had.from === a && had.to === b)) continue;
				let lo = at(j);
				let hi = at(j + 1);
				while (hi - lo > 1) {
					const mid = (lo + hi) / 2;
					const v = stateAt(mid, readsOf(j), j);
					if ((v < 0 ? b : v) === a) lo = mid;
					else hi = mid;
				}
				cross.set(j, { from: a, to: b, at: hi });
			}
			let full = 0;
			for (let j = oldest + 1; j < k; j++) full += dur(j, at(j), at(j + 1));
			env.full = full;
			const first = fill.get(oldest)!;
			let alike = true;
			for (let j = oldest + 1; j <= k + 1 && alike; j++) alike = fill.get(j) === first;
			env.steady = alike ? first : NaN;
			env.zones = new Map();
			for (let j = oldest; j <= k + 1; j++) widenAll(env.zones, env.reads.get(j)!);
			env.k = k;
		}
		const span = LAGRANGE_RAMP_STEPS * step;
		const time = env.full + dur(oldest, tEnd - span, at(oldest + 1)) + dur(k, at(k), tEnd);
		return Math.min(1, Math.max(0, time / span));
	}

	/** Earliest time past `tEnd` where a record ranked above the head's starts
	 *  to answer, which ends the head's piece. */
	private takeover(records: FrameRecord[], head: FrameFix, tEnd: number): number {
		let t = Math.min(head.record.probe.subEndEt[head.subIdx], head.record.toEt);
		for (const r of records) {
			if (r.rank >= head.record.rank) break;
			t = Math.min(t, coverageStartAfter(r, tEnd));
		}
		return t;
	}

	private sample(
		req: TrailRequest,
		walk: Walk,
		records: FrameRecord[],
		s: Sampling,
		cut: Cut | null,
		fade: number
	): Pick<Built, 'window' | 't1Lo' | 't1From' | 't1Hi' | 't0Lo' | 't0Hi' | 'cutD' | 'cutAt'> & {
		/** The budget ran out in the data. */
		truncated: boolean;
		/** Date of the oldest data sample taken. */
		sampledTo: number;
	} {
		let samples: TrailSample[] = [];
		let gaps: number[] = [];
		/** Length past the head's segment at each sample, holes counted as the
		 *  chord across them. */
		const rests: number[] = [];
		const landed = req.landedFromEt !== undefined && jdToEt(req.jd) > req.landedFromEt;
		const headSample: TrailSample = { et: NaN, x: req.head[0], y: req.head[1], z: req.head[2] };
		let lastX = req.head[0];
		let lastY = req.head[1];
		let lastZ = req.head[2];
		let rest = 0;
		let headSeg = 0;
		const add = (v: TrailSample, drawn: boolean): void => {
			const seg = Math.hypot(v.x - lastX, v.y - lastY, v.z - lastZ);
			if (samples.length === 0) headSeg = drawn ? seg : 0;
			else rest += seg;
			rests.push(rest);
			samples.push(v);
			lastX = v.x;
			lastY = v.y;
			lastZ = v.z;
		};
		let t1Lo = -Infinity;
		let t1From = -Infinity;
		let t1Hi = Infinity;
		let tail: [number, number] = [-Infinity, Infinity];
		let full = true;
		// A full escape's length does not depend on the data past it.
		const whole = cut?.share === 1;
		let enough = false;
		/** {@link rest} at the oldest sample of the bound trail. */
		let restBound = 0;
		const bound = cut?.bound ?? NaN;
		/** Oldest vertex of the newer piece, which this one may join. */
		let joinFrom: TrailSample | null = landed ? null : headSample;
		let newer: Piece | null = null;
		const pieces = walk.pieces;
		for (let i = 0; i < pieces.length && full && !enough; i++) {
			const piece = pieces[i];
			const got = piece.kepler ? sampleKepler(piece, s) : sampleChebyshev(piece, s);
			if (i === 0) {
				t1Lo = got.list.length > 0 ? got.list[0].et : piece.tS;
				t1From = got.nextFrom ?? -Infinity;
				t1Hi = piece.endEdge ? Infinity : got.next;
				// A start edge sample comes in once the head is past it.
				const lo = rangeOf(piece).lo;
				if (piece.startEdge && !(lo < tEndOf(piece))) t1Hi = Math.min(t1Hi, lo);
			}
			tail = got.tail;
			const list = got.list;
			if (list.length > 0) {
				const joins =
					joinFrom !== null &&
					(newer === null ||
						(newer.contiguous &&
							newer.tS === piece.tE &&
							distance(joinFrom, list[0]) <= epsBetween(joinFrom, list[0], s.floor)));
				if (!joins && gaps[gaps.length - 1] !== samples.length) gaps.push(samples.length);
			}
			let inner = 0;
			for (let k = 0; k < list.length; k++) {
				if (samples.length >= MAX_TRAIL_SAMPLES) {
					full = false;
					break;
				}
				if (got.gaps?.[inner] === k) {
					inner++;
					if (gaps[gaps.length - 1] !== samples.length) gaps.push(samples.length);
				}
				add(list[k], gaps[gaps.length - 1] !== samples.length);
				if (!(list[k].et < bound)) restBound = rest;
				if (whole && samples.length > 1 && rest >= cutStep(cut!, NaN, headSeg) * cut!.quantum) {
					enough = true;
					break;
				}
			}
			joinFrom = list.length > 0 ? list[list.length - 1] : i === 0 ? joinFrom : null;
			newer = piece;
		}
		const oldest = pieces[pieces.length - 1];
		let model = samples.length;
		const sampledTo = samples[model - 1]?.et ?? NaN;
		const data = enough ? NaN : rest;
		const dataBound = enough ? NaN : Number.isNaN(bound) ? rest : restBound;
		let cutAt = NaN;
		let cutInData = false;
		if (cut) {
			cutAt = cutStep(cut, dataBound, headSeg);
			const keep = cutAt * cut.quantum;
			const from = samples[model - 1];
			const anchored =
				oldest &&
				from &&
				from.et >= oldest.record.probe.subStartEt[oldest.i0] &&
				from.et <= oldest.record.probe.subEndEt[oldest.i0];
			let conicAt: ((et: number) => TrailSample | null) | null = null;
			if (keep > data && full && anchored) {
				const { probe, mu } = oldest.record;
				const conic = sampleEscapeConic(probe, oldest.i0, mu, from, s);
				conicAt = conic.at;
				for (const v of conic.list) {
					if (samples.length >= MAX_TRAIL_SAMPLES) break;
					add(v, true);
					if (rest >= keep) break;
				}
			}
			// The end at the length kept: on the path, at the date that share of
			// the chord into it is flown.
			let i = 1;
			while (i < samples.length && rests[i] < keep) i++;
			if (i < samples.length) {
				cutInData = i < model;
				const a = samples[i - 1];
				const b = samples[i];
				const u = Math.min(1, (keep - rests[i - 1]) / (rests[i] - rests[i - 1]));
				const drawn = !gaps.includes(i);
				samples = samples.slice(0, i);
				gaps = gaps.filter((g) => g < i);
				if (drawn && u > 0) {
					const et = a.et + u * (b.et - a.et);
					const end = (cutInData ? placeAt(records, et) : conicAt?.(et)) ?? {
						et,
						x: a.x + u * (b.x - a.x),
						y: a.y + u * (b.y - a.y),
						z: a.z + u * (b.z - a.z)
					};
					samples.push(end);
				}
				if (cutInData) model = samples.length;
			}
		}
		// A window starting earlier reads the coverage before a start edge.
		let t0Lo = walk.olderEnd;
		let t0Hi = oldest ? oldest.cS : -Infinity;
		if (oldest && !oldest.startEdge) [t0Lo, t0Hi] = tail;
		// A full escape cut in its data reads nothing older. One cut on the
		// conic keeps its tail, which the conic is anchored on, as does one
		// partly escaping, whose cut follows the length of all its data. One
		// cut by count keeps its newest samples while it starts before the
		// last of them.
		if (cutInData && whole) [t0Lo, t0Hi] = [-Infinity, Infinity];
		else if (!full) [t0Lo, t0Hi] = [-Infinity, sampledTo];
		else if (samples.length === 0) t0Hi = -Infinity;
		return {
			window: {
				samples,
				gaps,
				fullReach: fade,
				model,
				scale: s.scale,
				viewScale: s.viewScale
			},
			t1Lo,
			t1From,
			t1Hi,
			t0Lo,
			t0Hi,
			cutD: dataBound,
			cutAt,
			truncated: !full,
			sampledTo
		};
	}

	/** The trail is hidden at `nowMs`. What it keeps goes: it holds the probe
	 *  records of chunks that may be gone. The chunks it holds go once it has
	 *  been hidden for {@link HOLD_GRACE_MS}; till then they come after those
	 *  of the shown trails. */
	release(nowMs: number): void {
		this.store.setHoldShown(this.probeId, false);
		this.built = null;
		this.walked = null;
		this.walkedOther = null;
		this.escaped = null;
		this.escapeKept = null;
		this.envelope = null;
		this.tipAt = null;
		this.tipMemo = null;
		this.memo.clear();
		this.hiddenSince ??= nowMs;
		if (nowMs - this.hiddenSince >= HOLD_GRACE_MS) this.store.releaseChunks(this.probeId);
	}

	/** The trail is shown, whether or not it is drawn again: the next hide
	 *  starts its grace afresh. A paused clock may show it without a window. */
	shown(): void {
		this.hiddenSince = undefined;
		this.store.setHoldShown(this.probeId, true);
	}

	/** The trail's probe leaves the scene: what it holds goes at once. */
	drop(): void {
		this.clear();
		this.memo.clear();
	}

	/** Nothing to draw: the next window starts afresh. */
	private clear(): null {
		this.built = null;
		this.walked = null;
		this.walkedOther = null;
		this.escaped = null;
		this.escapeKept = null;
		this.envelope = null;
		this.tipAt = null;
		this.tipMemo = null;
		this.store.releaseChunks(this.probeId);
		return null;
	}
}
