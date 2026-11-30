/**
 * The line of a probe trail. Each visible refresh asks the trail for its
 * window at the date and writes it only when its samples changed. The head
 * is the body itself and is written every frame it moves.
 *
 * Vertices are float32 and relative to where the camera stood at their last
 * write, so they round finest where they are seen from: a basis that lags the
 * camera (a focus fly) costs no precision. Where the basis or the frame body
 * moves, the shift goes to the material as `drift`, so a trail that holds is
 * not rewritten. A Lagrange trail is laid out in the Sun–Earth frame, which
 * does not turn with the date, and the material turns it into the drawn
 * frame. A trail part way into or out of a Lagrange one is drawn turned by
 * that share of the Sun–Earth line's turn since each vertex's date: each
 * vertex carries its age in that turn, and the material turns it by the
 * share, so the drawing moves with the date at no cost per frame. A rewrite
 * comes once float32 rounding could show. The oldest end, where it falls
 * inside its oldest segment, is the place on the path at the window's start,
 * and moves with the date like the head. The fade is read along the drawn
 * line in the material from each vertex's length along it, so it follows both
 * ends with no rewrite.
 */

import { Line, Matrix3, Mesh, Vector3, type ShaderMaterial } from 'three';
import type { PositionedBody } from '#lib/types/objects.ts';
import type {
	CameraFrame,
	TrailRequest,
	TrailSample,
	TrailWindow
} from '#lib/fetch/position/probes/trail.ts';
import { etToTdbJd, tdbToUtc } from '#lib/time/jd.ts';
import { PARTIAL_TRAIL_REACH } from './points';
import {
	buildFatLineFromThin,
	buildThinLineFromArrays,
	commitTrail,
	getTrailWorkingArrays,
	resizeTrail,
	uploadTrail,
	writeTrailPoints
} from './geometry';
import { fadeAlong } from './material';
import { SUN_EARTH_MAX_SPIN, earthHeliocentric, toSunEarthFrame } from './lagrange-frame';
import { classifyLagrange } from '#lib/math/orbit/lagrange.ts';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { EARTH_ID } from '#lib/constants.ts';
import type { TrailView } from './refresh';

type Vec3 = [number, number, number];

/** Points a new probe line has room for. It grows on its first write. */
const INITIAL_CAPACITY = 16;
/** float32 rounding of a vertex, as a share of its distance from the basis
 *  it was written against, with a margin. */
const FLOAT32_SHARE = 2 ** -22;

/** What a probe line last wrote. */
export interface ProbeLineState {
	window: TrailWindow | null;
	/** Added to a laid-out place (relative to the frame body) to give the
	 *  written vertex: minus where the camera was at the last full write. */
	writeOff: Vec3;
	/** Turn from the laid-out frame into the drawn one, rad, and each
	 *  vertex's own turn first, per unit of its age ({@link drawnTurn}). The
	 *  material applies both. */
	turn: number;
	perAge: number;
	/** The trail may turn with the Sun–Earth line: it is about Earth. */
	turning: boolean;
	/** Laid out in the Sun–Earth frame, and the Sun–Earth line's longitude at
	 *  the last full write, which vertex ages count from. */
	laidLagrange: boolean;
	lonAt: number;
	/** {@link perAge} at the last full write, and the largest age and age
	 *  times distance from the frame body of its vertices: how far a change of
	 *  turn moves them, for the rounding test. */
	perAgeAt: number;
	maxAge: number;
	maxAgeR: number;
	/** What the material adds to a turned vertex to place it relative to the
	 *  basis. */
	drift: Vector3;
	/** Camera relative to the frame body at the last full write, laid out. */
	camAt: Vec3;
	/** Least distance from that camera to a vertex. */
	nearest: number;
	/** Drawn vertices: date (UTC JD) and whether each ends a gap. */
	jds: Float64Array;
	hidden: Uint8Array;
	count: number;
	/** First drawn vertex of the extrapolated piece; `count` when none. */
	modelFrom: number;
	/** The window's {@link ProbeTrail.tip} last drawn, and the place of the
	 *  oldest sample it stands for, laid out. */
	tip: TrailSample | null;
	/** The last vertex's age is its date's: a tip written while no vertex
	 *  turned by its age left it as it was. */
	tipAged: boolean;
	tail: Vec3;
	tailJd: number;
	/** Date and camera (relative to the frame body) of the last refresh. */
	askedJd: number;
	askedCam: Vec3;
}

/** UTC JD of a sample, kept on it once asked for. */
export function sampleJd(s: TrailSample & { jd?: number }): number {
	return (s.jd ??= tdbToUtc(etToTdbJd(s.et)));
}

/** Build an empty probe trail line. It draws on its first visible refresh. */
export function makeProbeTrailLine(
	body: PositionedBody,
	color: string,
	fat: boolean,
	lineWidth: number
): Line | Mesh {
	const posArr = new Float32Array(INITIAL_CAPACITY * 3);
	const trail = new Float32Array(INITIAL_CAPACITY);
	const full = new Float32Array(INITIAL_CAPACITY);
	const obj = fat
		? buildFatLineFromThin(INITIAL_CAPACITY, posArr, trail, full, 0, color, lineWidth)
		: buildThinLineFromArrays(posArr, trail, full, 0, color);
	obj.frustumCulled = false;
	obj.visible = false;
	const oc = body.orbitCenter;
	obj.userData.orbitCenter = new Vector3(oc?.[0] ?? 0, oc?.[1] ?? 0, oc?.[2] ?? 0);
	obj.userData.useTrail = true;
	obj.userData.isOpenCurve = true;
	const state: ProbeLineState = {
		window: null,
		writeOff: [0, 0, 0],
		turn: 0,
		perAge: 0,
		turning: false,
		laidLagrange: false,
		lonAt: 0,
		perAgeAt: 0,
		maxAge: 0,
		maxAgeR: 0,
		drift: new Vector3(),
		camAt: [0, 0, 0],
		nearest: 0,
		jds: new Float64Array(INITIAL_CAPACITY),
		hidden: new Uint8Array(INITIAL_CAPACITY),
		count: 0,
		modelFrom: 0,
		tip: null,
		tipAged: true,
		tail: [0, 0, 0],
		tailJd: NaN,
		askedJd: NaN,
		askedCam: [NaN, NaN, NaN]
	};
	obj.userData.probeLine = state;
	obj.userData.drift = state.drift;
	fadeAlong(obj.material as ShaderMaterial);
	if (fat) {
		obj.userData.isFatLine = true;
		obj.userData.thinPositions = posArr;
		obj.userData.thinTrailAlphas = trail;
		obj.userData.thinFullAlphas = full;
	}
	return obj;
}

function sameWindow(a: TrailWindow | null, b: TrailWindow): boolean {
	if (a === b) return true;
	if (!a || a.samples.length !== b.samples.length || a.gaps.length !== b.gaps.length) return false;
	if (a.fullReach !== b.fullReach || a.model !== b.model) return false;
	for (let k = 0; k < a.gaps.length; k++) if (a.gaps[k] !== b.gaps[k]) return false;
	for (let k = 0; k < a.samples.length; k++) if (a.samples[k] !== b.samples[k]) return false;
	return true;
}

/** Move the material's share of the drift to `x, y, z`. The renderer sets
 *  `uCenterOffset` to drift minus camera each frame; a write after that pass
 *  must move it by the change. */
function setDrift(line: Line | Mesh, st: ProbeLineState, x: number, y: number, z: number): void {
	const u = (line.material as ShaderMaterial).uniforms?.uCenterOffset?.value as Vector3 | undefined;
	u?.set(u.x + x - st.drift.x, u.y + y - st.drift.y, u.z + z - st.drift.z);
	st.drift.set(x, y, z);
}

/** Turn the drawing as {@link drawnTurn} says and place it against the
 *  frame body's offset `off` from the basis. */
function place(
	line: Line | Mesh,
	st: ProbeLineState,
	off: Readonly<Vec3>,
	angle: number,
	perAge: number
): void {
	const uniforms = (line.material as ShaderMaterial).uniforms;
	if (angle !== st.turn) {
		const [c, s] = [Math.cos(angle), Math.sin(angle)];
		(uniforms?.uTurn?.value as Matrix3 | undefined)?.set(c, 0, s, 0, 1, 0, -s, 0, c);
		st.turn = angle;
	}
	if (uniforms?.uPerAge) uniforms.uPerAge.value = perAge;
	st.perAge = perAge;
	const v: Vec3 = [...st.writeOff];
	turnOut(angle, v);
	setDrift(line, st, off[0] - v[0], off[1] - v[1], off[2] - v[2]);
}

/**
 * The turn at `jd` of a trail laid out in the Sun–Earth frame
 * (`laidLagrange`) or not, drawn with `share` of the turn into the frame
 * co-rotating with the Sun–Earth line: each vertex turned by `share` of the
 * line's turn since its date. Split into the material's two uniforms, so a
 * frame costs no per-vertex work: `angle` for the whole trail and `perAge`
 * per unit of a vertex's age (`lonAt` less the line's longitude at its date).
 * `lon` is the line's longitude at `jd` where vertices turn by age, else NaN.
 */
export function drawnTurn(
	laidLagrange: boolean,
	share: number,
	lonAt: number,
	jd: number
): { angle: number; perAge: number; lon: number } {
	const laid = laidLagrange ? 1 : 0;
	if (share === laid) return { angle: laid ? earthHeliocentric(jd).lon : 0, perAge: 0, lon: NaN };
	const lon = earthHeliocentric(jd).lon;
	return { angle: laid * lonAt + share * (lon - lonAt), perAge: share - laid, lon };
}

/** A vertex's own turn about the frame body before the whole-trail one, as
 *  the material does it: `v` is written against `pivot` (the origin the
 *  vertices were written against, relative to the frame body). */
export function turnVertex(perAge: number, age: number, pivot: Readonly<Vec3>, v: number[]): void {
	const a = perAge * age;
	if (a === 0) return;
	const s = Math.sin(a);
	const h = Math.sin(a / 2);
	const cm = -2 * h * h;
	const qx = v[0] + pivot[0];
	const qz = v[2] + pivot[2];
	v[0] += cm * qx + s * qz;
	v[2] += -s * qx + cm * qz;
}

/** A laid-out vector in the drawn frame: the inverse of
 *  {@link toSunEarthFrame} at the longitude `angle`. */
export function turnOut(angle: number, v: number[] | Float64Array): void {
	if (angle === 0) return;
	const c = Math.cos(angle);
	const s = Math.sin(angle);
	const x = v[0];
	const z = v[2];
	v[0] = x * c + z * s;
	v[2] = -x * s + z * c;
}

/** Take the drawing away. */
function clearLine(line: Line | Mesh, st: ProbeLineState): void {
	st.window = null;
	st.tip = null;
	if (st.count === 0) return;
	st.count = 0;
	st.modelFrom = 0;
	const { posArr, trailArr, fullArr } = getTrailWorkingArrays(line);
	commitTrail(line, posArr, trailArr, fullArr, 0, true, true);
}

/**
 * Draw the probe's trail at `jd` against `basis`. A window that holds writes
 * only its head, so a frame costs a few vertices; a rewrite comes when its
 * samples change, or when the drift grows large enough for float32 rounding
 * to show.
 */
export function refreshProbeTrail(
	body: PositionedBody,
	line: Line | Mesh,
	basis: Readonly<Vec3>,
	jd: number,
	view?: TrailView
): void {
	const st = line.userData.probeLine as ProbeLineState;
	const req = trailRequest(body, basis, jd, view);
	st.askedJd = jd;
	st.askedCam = viewCamera(body, basis, view) ?? [NaN, NaN, NaN];
	const win = req && body.probeTrail?.window(req);
	if (!req) body.probeTrail?.unasked();
	if (!req || !win) return clearLine(line, st);
	const oc = body.orbitCenter!;
	const off: Vec3 = [oc[0] - basis[0], oc[1] - basis[1], oc[2] - basis[2]];
	const share = body.probeTrail!.turnShare();
	const turn = st.turning ? drawnTurn(st.laidLagrange, share, st.lonAt, jd) : NO_TURN;
	if (
		!sameWindow(st.window, win) ||
		st.laidLagrange !== req.lagrange ||
		!precise(st, cameraAsWritten(req.camera, st.laidLagrange, turn), view, share)
	) {
		writeFull(line, body, st, win, req, off, share);
		return;
	}
	place(line, st, off, turn.angle, turn.perAge);
	const { posArr, turnArr, trailArr } = getTrailWorkingArrays(line);
	const head = layoutHead(req);
	const [wx, wy, wz] = st.writeOff;
	const hx = Math.fround(head[0] + wx);
	const hy = Math.fround(head[1] + wy);
	const hz = Math.fround(head[2] + wz);
	// The head's age matters only while its vertex turns by it.
	const age = turn.perAge !== 0 ? Math.fround(st.lonAt - turn.lon) : turnArr[0];
	const ages = turn.perAge !== 0 ? turnArr : undefined;
	st.jds[0] = jd;
	const n = st.count;
	if (posArr[0] !== hx || posArr[1] !== hy || posArr[2] !== hz || turnArr[0] !== age) {
		// A gap at the head lays a hidden copy of it next: it moves with it, or
		// the segment between them is drawn.
		const points = win.gaps[0] === 0 ? 2 : 1;
		for (let k = 0; k < points; k++) {
			posArr[3 * k] = hx;
			posArr[3 * k + 1] = hy;
			posArr[3 * k + 2] = hz;
			turnArr[k] = age;
			st.jds[k] = jd;
		}
		writeTrailPoints(line, posArr, 0, points, n, ages);
	}
	const tip = body.probeTrail!.tip();
	const last = n - 1;
	if (tip !== st.tip) {
		st.tip = tip;
		const v = tip ? layoutSample(tip, req.lagrange, tipScratch) : st.tail;
		const at = tip ? sampleJd(tip) : st.tailJd;
		const i = 3 * last;
		posArr[i] = v[0] + wx;
		posArr[i + 1] = v[1] + wy;
		posArr[i + 2] = v[2] + wz;
		st.jds[last] = at;
		// Its age matters only while its vertex turns by it.
		const aged = turn.perAge !== 0;
		const tipAge = aged || st.perAgeAt !== 0 ? st.lonAt - earthHeliocentric(at).lon : 0;
		if (aged) turnArr[last] = tipAge;
		st.tipAged = aged || !st.turning;
		writeTrailPoints(line, posArr, last, 1, n, aged ? turnArr : undefined);
		// A tip that passes closer to the camera than the last write's vertices
		// rounds coarser there.
		const q = nearScratch;
		for (let c = 0; c < 3; c++) q[c] = v[c];
		if (st.perAgeAt !== 0) turnVertex(st.perAgeAt, tipAge, ORIGIN, q);
		const cam = st.camAt;
		st.nearest = Math.min(st.nearest, Math.hypot(q[0] - cam[0], q[1] - cam[1], q[2] - cam[2]));
	} else if (!st.tipAged && turn.perAge !== 0) {
		turnArr[last] = st.lonAt - earthHeliocentric(st.jds[last]).lon;
		st.tipAged = true;
		writeTrailPoints(line, posArr, last, 1, n, turnArr);
	}
	setAlong(line, st, turn.perAge, posArr, turnArr, trailArr);
}

/** The tip laid out, and as the last write turned it, for one refresh at a
 *  time. */
const tipScratch: Vec3 = [0, 0, 0];
const nearScratch: Vec3 = [0, 0, 0];

/** A sample relative to the frame body, in the frame the trail is laid out
 *  in, written into `v`. */
function layoutSample(s: TrailSample, lagrange: boolean, v: Vec3 = [0, 0, 0]): Vec3 {
	v[0] = s.x;
	v[1] = s.y;
	v[2] = s.z;
	if (lagrange) toSunEarthFrame(sampleJd(s), v);
	return v;
}

const dA = [0, 0, 0];
const dB = [0, 0, 0];
const pivotAt: Vec3 = [0, 0, 0];

/** Length of the written segment `a`–`b` as drawn at `perAge`, before the
 *  whole-trail turn (which keeps lengths). */
function drawnSegment(
	posArr: Float32Array,
	turnArr: Float32Array,
	perAge: number,
	a: number,
	b: number
): number {
	for (let c = 0; c < 3; c++) {
		dA[c] = posArr[3 * a + c];
		dB[c] = posArr[3 * b + c];
	}
	if (perAge !== 0) {
		turnVertex(perAge, turnArr[a], pivotAt, dA);
		turnVertex(perAge, turnArr[b], pivotAt, dB);
	}
	return Math.hypot(dA[0] - dB[0], dA[1] - dB[1], dA[2] - dB[2]);
}

/** The fade's ends along the drawn line ({@link fadeAlong}): the head and
 *  the tip, which move between full writes, as drawn at `perAge`. The other
 *  vertices carry their lengths along it from the first past the head. Runs
 *  every frame for every shown trail, so it allocates nothing. */
function setAlong(
	line: Line | Mesh,
	st: ProbeLineState,
	perAge: number,
	posArr: Float32Array,
	turnArr: Float32Array,
	trailArr: Float32Array
): void {
	const n = st.count;
	const u = (line.material as ShaderMaterial).uniforms?.uAlong?.value as Vector3 | undefined;
	if (!u || n < 2) return;
	for (let c = 0; c < 3; c++) pivotAt[c] = -st.writeOff[c];
	if (n === 2) {
		u.x = -drawnSegment(posArr, turnArr, perAge, 0, 1);
		u.y = 0;
		return;
	}
	// Segments into the ends of a gap add no length.
	u.x = st.hidden[1] ? 0 : -drawnSegment(posArr, turnArr, perAge, 0, 1);
	u.y = trailArr[n - 2] + drawnSegment(posArr, turnArr, perAge, n - 2, n - 1);
}

const NO_TURN = { angle: 0, perAge: 0, lon: NaN };

/** The camera of a request, in the frame the vertices of the last write lie
 *  in before the material's whole-trail turn: a trail drawn with a Lagrange
 *  share other than its layout's turns as a whole against that layout. */
function cameraAsWritten(
	camera: Readonly<Vec3> | null,
	laidLagrange: boolean,
	turn: { angle: number; lon: number }
): Readonly<Vec3> | null {
	if (!camera) return null;
	const lineLon = laidLagrange ? (Number.isNaN(turn.lon) ? turn.angle : turn.lon) : 0;
	const d = lineLon - turn.angle;
	if (d === 0) return camera;
	const v = [camera[0], camera[1], camera[2]];
	turnOut(d, v);
	return v as Vec3;
}

/** The head relative to the frame body, in the frame the trail is laid out
 *  in. */
function layoutHead(req: TrailRequest): Vec3 {
	const head: Vec3 = [req.head[0], req.head[1], req.head[2]];
	if (req.lagrange) toSunEarthFrame(req.jd, head);
	return head;
}

/** A probe line whose date or camera changed since its last refresh. A
 *  paused clock runs no position pass, and a camera that moves still changes
 *  what the trail refines. */
export function probeTrailStale(
	body: PositionedBody,
	line: Line | Mesh,
	basis: Readonly<Vec3>,
	jd: number,
	view: TrailView | undefined
): boolean {
	const st = line.userData.probeLine as ProbeLineState | undefined;
	const oc = body.orbitCenter;
	if (!st || !view || !oc) return false;
	const c = st.askedCam;
	return (
		jd !== st.askedJd ||
		view.camX - (oc[0] - basis[0]) !== c[0] ||
		view.camY - (oc[1] - basis[1]) !== c[1] ||
		view.camZ - (oc[2] - basis[2]) !== c[2]
	);
}

/** The vertices of the last write still round finely enough where the
 *  camera now is. With no view there is no camera to write against. A
 *  vertex's own turn moves it as the share changes, and rounds against the
 *  origin the vertices were written against by its turn. */
function precise(
	st: ProbeLineState,
	camera: Readonly<Vec3> | null,
	view: TrailView | undefined,
	share: number
): boolean {
	if (!view || !camera) return false;
	const [wx, wy, wz] = st.writeOff;
	const moved = Math.hypot(
		camera[0] - st.camAt[0],
		camera[1] - st.camAt[1],
		camera[2] - st.camAt[2]
	);
	let near = st.nearest - moved;
	// The camera relative to the origin the vertices were written against,
	// and that origin's share of a turned vertex's rounding.
	let far = Math.hypot(camera[0] + wx, camera[1] + wy, camera[2] + wz);
	if (st.maxAgeR > 0) {
		const perAge = share - (st.laidLagrange ? 1 : 0);
		near -= Math.abs(perAge - st.perAgeAt) * st.maxAgeR;
		far += Math.abs(perAge) * st.maxAge * Math.hypot(wx, wy, wz);
	}
	return near > 0 && far * FLOAT32_SHARE <= near * view.tolAngle;
}

/** Walk the vertices a window draws, head first, relative to the frame body
 *  in the frame it is laid out in (the Sun–Earth frame for a Lagrange trail;
 *  {@link drawnTurn} turns it into the drawn one). A gap is two hidden
 *  vertices on the two ends it leaves undrawn. `model` marks the vertices of
 *  the extrapolated piece. `tip` stands for the oldest sample. */
export function layoutWindow(
	win: TrailWindow,
	headRel: Readonly<Vec3>,
	jd: number,
	lagrange: boolean,
	put: (x: number, y: number, z: number, jd: number, hidden: boolean, model: boolean) => void,
	tip: TrailSample | null = null
): void {
	const { samples, gaps } = win;
	const v = new Float64Array(3);
	v[0] = headRel[0];
	v[1] = headRel[1];
	v[2] = headRel[2];
	if (lagrange) toSunEarthFrame(jd, v);
	put(v[0], v[1], v[2], jd, false, false);
	let g = 0;
	let px = v[0];
	let py = v[1];
	let pz = v[2];
	let pjd = jd;
	for (let k = 0; k < samples.length; k++) {
		const s = tip && k === samples.length - 1 ? tip : samples[k];
		const at = sampleJd(s);
		v[0] = s.x;
		v[1] = s.y;
		v[2] = s.z;
		if (lagrange) toSunEarthFrame(at, v);
		const model = k >= win.model;
		if (gaps[g] === k) {
			g++;
			put(px, py, pz, pjd, true, model);
			put(v[0], v[1], v[2], at, true, model);
		}
		put(v[0], v[1], v[2], at, false, model);
		px = v[0];
		py = v[1];
		pz = v[2];
		pjd = at;
	}
}

/** The camera relative to the frame body, as the trail is drawn. */
function viewCamera(
	body: PositionedBody,
	basis: Readonly<Vec3>,
	view: TrailView | undefined
): Vec3 | null {
	const oc = body.orbitCenter;
	if (!view || !oc) return null;
	return [
		view.camX - (oc[0] - basis[0]),
		view.camY - (oc[1] - basis[1]),
		view.camZ - (oc[2] - basis[2])
	];
}

/** The Sun–Earth frame, which a Lagrange trail refines and sweeps its
 *  revolution in: drawn co-rotating as of the date, it differs from that
 *  frame by one turn for the whole trail. */
const SUN_EARTH_FRAME: CameraFrame = {
	id: 'sun-earth',
	at(et, x, y, z) {
		const v: Vec3 = [x, y, z];
		toSunEarthFrame(tdbToUtc(etToTdbJd(et)), v);
		return v;
	}
};

/** The placer's Lagrange test at a date, with Earth's heliocentric place
 *  from the series the Sun–Earth frame is drawn with: a trail reads it at
 *  past dates to tell when its craft left the envelope. Scene axes. */
function inLagrangeEnvelope(et: number, x: number, y: number, z: number): boolean {
	const { lon, r } = earthHeliocentric(tdbToUtc(etToTdbJd(et)));
	const d = kmToScene(r * AU_KM);
	return classifyLagrange([x, y, z], [-d * Math.cos(lon), 0, d * Math.sin(lon)]) !== null;
}

const EARTH_ENVELOPE = {
	inside: inLagrangeEnvelope,
	frame: SUN_EARTH_FRAME,
	spin: SUN_EARTH_MAX_SPIN,
	lon: (et: number) => earthHeliocentric(tdbToUtc(etToTdbJd(et))).lon
};

/** The request a refresh makes of the trail. */
export function trailRequest(
	body: PositionedBody,
	basis: Readonly<Vec3>,
	jd: number,
	view: TrailView | undefined
): TrailRequest | null {
	const head = body.position;
	const oc = body.orbitCenter;
	if (!head || !oc) return null;
	const lagrange = body.lagrangeTrail ?? false;
	const camera = viewCamera(body, basis, view);
	if (lagrange && camera) toSunEarthFrame(jd, camera);
	return {
		jd,
		frameKey: body.data.parentId,
		lagrange,
		landedFromEt: body.landedFromEt,
		head: [head[0] - oc[0], head[1] - oc[1], head[2] - oc[2]],
		camera,
		toCameraFrame: lagrange ? SUN_EARTH_FRAME : undefined,
		spin: lagrange ? SUN_EARTH_MAX_SPIN : undefined,
		// Chords within half a pixel: twice the rewrite allowance.
		tolAngle: view ? 2 * view.tolAngle : 0,
		frameRadius: body.orbitCenterRadius ?? 0,
		envelope: body.data.parentId === EARTH_ID ? EARTH_ENVELOPE : undefined
	};
}

function writeFull(
	line: Line | Mesh,
	body: PositionedBody,
	st: ProbeLineState,
	win: TrailWindow,
	req: TrailRequest,
	off: Vec3,
	share: number
): void {
	const total = 1 + win.samples.length + 2 * win.gaps.length;
	let { capacity } = getTrailWorkingArrays(line);
	if (total > capacity) {
		capacity = 2 ** Math.ceil(Math.log2(total));
		resizeTrail(line, capacity);
		st.jds = new Float64Array(capacity);
		st.hidden = new Uint8Array(capacity);
	}
	const { posArr, trailArr, fullArr, turnArr } = getTrailWorkingArrays(line);
	const tip = body.probeTrail?.tip() ?? null;
	st.turning = req.lagrange || req.envelope !== undefined;
	st.laidLagrange = req.lagrange;
	st.lonAt = st.turning ? earthHeliocentric(req.jd).lon : 0;
	const turn = st.turning ? drawnTurn(req.lagrange, share, st.lonAt, req.jd) : NO_TURN;
	const camera = req.camera;
	// Written against the camera; with none, against the basis.
	const origin: Vec3 = camera ? [camera[0], camera[1], camera[2]] : [-off[0], -off[1], -off[2]];
	if (!camera) turnOut(-turn.angle, origin);
	const [ox, oy, oz] = origin;
	let nearest = Infinity;
	let maxAge = 0;
	let maxAgeR = 0;
	let n = 0;
	let modelFrom = -1;
	// Where each vertex turns by its age, the line is drawn bent from its
	// layout: the camera and the fade read it as drawn.
	const bent = turn.perAge !== 0;
	if (bent && drawnScratch.length < 3 * capacity) drawnScratch = new Float32Array(3 * capacity);
	const q = [0, 0, 0];
	// Each vertex's length along the line as drawn from the first past the
	// head, which the material fades by; the two ends' lengths are its
	// uniforms (setAlong).
	let along = 0;
	layoutWindow(
		win,
		req.head,
		req.jd,
		req.lagrange,
		(x, y, z, at, hidden, model) => {
			if (model && modelFrom < 0) modelFrom = n;
			posArr[n * 3] = x - ox;
			posArr[n * 3 + 1] = y - oy;
			posArr[n * 3 + 2] = z - oz;
			const age = st.turning ? st.lonAt - earthHeliocentric(at).lon : 0;
			turnArr[n] = age;
			maxAge = Math.max(maxAge, Math.abs(age));
			maxAgeR = Math.max(maxAgeR, Math.abs(age) * Math.hypot(x, y, z));
			st.jds[n] = at;
			st.hidden[n] = hidden ? 1 : 0;
			q[0] = x;
			q[1] = y;
			q[2] = z;
			if (bent) {
				turnVertex(turn.perAge, age, ORIGIN, q);
				drawnScratch[n * 3] = q[0] - ox;
				drawnScratch[n * 3 + 1] = q[1] - oy;
				drawnScratch[n * 3 + 2] = q[2] - oz;
			}
			if (camera) {
				nearest = Math.min(
					nearest,
					Math.hypot(q[0] - camera[0], q[1] - camera[1], q[2] - camera[2])
				);
			}
			if (n > 1 && !hidden) {
				const d = bent ? drawnScratch : posArr;
				const i = 3 * n;
				along += Math.hypot(d[i] - d[i - 3], d[i + 1] - d[i - 2], d[i + 2] - d[i - 1]);
			}
			trailArr[n] = along;
			fullArr[n] = hidden ? 0 : 1;
			n++;
		},
		tip
	);
	st.count = n;
	st.modelFrom = modelFrom < 0 ? n : modelFrom;
	st.window = win;
	st.writeOff = [-ox, -oy, -oz];
	st.perAgeAt = turn.perAge;
	st.maxAge = maxAge;
	st.maxAgeR = maxAgeR;
	const pivot = (line.material as ShaderMaterial).uniforms?.uPivot?.value as Vector3 | undefined;
	pivot?.set(ox, oy, oz);
	if (camera) st.camAt = [camera[0], camera[1], camera[2]];
	// Written with no camera: the next camera has nothing to keep.
	st.nearest = camera ? nearest : 0;
	place(line, st, off, turn.angle, turn.perAge);
	// The oldest sample, which a tip stands for while the window holds.
	const last = win.samples[win.samples.length - 1];
	st.tip = tip;
	st.tipAged = true;
	st.tail = last ? layoutSample(last, req.lagrange) : [0, 0, 0];
	st.tailJd = last ? sampleJd(last) : NaN;
	if (n < 2) {
		commitTrail(line, posArr, trailArr, fullArr, n, true, true);
		return;
	}
	// The body and the tip fade whatever the ends' lengths: the uniforms
	// place the rest between them.
	trailArr[0] = -ALONG_END;
	trailArr[n - 1] = ALONG_END;
	const u = (line.material as ShaderMaterial).uniforms?.uAlong?.value as Vector3 | undefined;
	u?.setZ(PARTIAL_TRAIL_REACH + win.fullReach * (1 - PARTIAL_TRAIL_REACH));
	setAlong(line, st, turn.perAge, posArr, turnArr, trailArr);
	uploadTrail(line, posArr, trailArr, fullArr, n, st.turning ? turnArr : undefined);
}

/** A length along the line past any trail's, which the fade reads as its
 *  body (negated) or its tip. */
const ALONG_END = 1e30;

const ORIGIN: Vec3 = [0, 0, 0];
/** A bent line's vertices as drawn, for one write at a time. */
let drawnScratch = new Float32Array(0);

/** Follow a new basis without a refresh, as on a focus change. */
export function rebaseProbeTrail(
	body: PositionedBody,
	line: Line | Mesh,
	basis: Readonly<Vec3>
): void {
	const st = line.userData.probeLine as ProbeLineState;
	const oc = body.orbitCenter;
	if (!oc || st.count === 0) return;
	place(line, st, [oc[0] - basis[0], oc[1] - basis[1], oc[2] - basis[2]], st.turn, st.perAge);
}
