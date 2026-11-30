import {
	type BufferAttribute,
	BufferGeometry,
	Float32BufferAttribute,
	InstancedBufferGeometry,
	InstancedInterleavedBuffer,
	InterleavedBufferAttribute,
	Line,
	Mesh
} from 'three';
import { makeFatTrailMaterial, makeTrailMaterial } from './material';
import { writeTrailAlphas } from './points';

// Draw order alone decides overlap between these depthWrite=false layers: after
// the cloud sphere so its dark side doesn't dim trails, and after point clouds
// (POINT_CLOUD_RENDER_ORDER) so trails draw over the dots.
const TRAIL_RENDER_ORDER = 3;

/** A fat line segment's corners: each one's side of the line (±1), its end (0
 *  at the segment's start, 1 at its end) and its part: 0 for the quad, then
 *  1 to 3 for the bevel that fills the outside of a sharp turn at its start. */
const CORNERS = [-1, 0, 0, 1, 0, 0, -1, 1, 0, 1, 1, 0, 0, 0, 1, 0, 0, 2, 0, 0, 3];
const CORNER_INDICES = [0, 1, 2, 2, 1, 3, 4, 5, 6];

/** The instanced buffer behind a fat line's attribute `name`. */
function instanced(geometry: BufferGeometry, name: string): InstancedInterleavedBuffer {
	return (geometry.getAttribute(name) as InterleavedBufferAttribute)
		.data as InstancedInterleavedBuffer;
}

/** Attributes on one buffer of `count` points, `stride` floats each, every
 *  one read a point further on than the one before. */
function setPointAttributes(
	geometry: BufferGeometry,
	names: readonly string[],
	count: number,
	stride: number
): void {
	const buffer = new InstancedInterleavedBuffer(new Float32Array(count * stride), stride);
	names.forEach((name, i) =>
		geometry.setAttribute(name, new InterleavedBufferAttribute(buffer, stride, i * stride))
	);
}

/**
 * Geometry for a fat line of up to `capacity` points, one instance per segment:
 * a quad the shader widens on screen, joins to its neighbours and cuts at the
 * camera, so it reads the points either side of the segment too. The corners
 * are the geometry's own, since disposing a geometry deletes the GL buffers of
 * all its attributes. Refresh paths fill the points via
 * {@link writeFatTrailVertices}.
 */
export function makeFatTrailGeometry(capacity: number): InstancedBufferGeometry {
	const geometry = new InstancedBufferGeometry();
	geometry.setAttribute('corner', new Float32BufferAttribute(CORNERS, 3));
	geometry.setIndex(CORNER_INDICES);
	// One more point at each end, for the neighbour the end joins with.
	setPointAttributes(geometry, ['segPrev', 'segStart', 'segEnd', 'segNext'], capacity + 2, 3);
	// Each point's age in the material's per-vertex turn, laid out alike.
	setPointAttributes(geometry, ['turnPrev', 'turnStart', 'turnEnd', 'turnNext'], capacity + 2, 1);
	// Trail alpha then full alpha, for each point.
	setPointAttributes(geometry, ['alphaStart', 'alphaEnd'], capacity, 2);
	geometry.instanceCount = 0;
	return geometry;
}

/** Fill a fat line with `n` points and their alpha ramps, and their ages
 *  in the material's per-vertex turn where `turnSrc` gives them. */
export function writeFatTrailVertices(
	geometry: BufferGeometry,
	posSrc: Float32Array,
	trailSrc: Float32Array,
	fullSrc: Float32Array,
	n: number,
	turnSrc?: Float32Array
): void {
	const points = instanced(geometry, 'segStart');
	const alphas = instanced(geometry, 'alphaStart');
	const m = Math.min(n, alphas.count);
	const arr = points.array as Float32Array;
	arr.set(posSrc.subarray(0, m * 3), 3);
	// The point past each end: around a closed line, the one across its seam, so
	// the seam joins like any other turn; else the end's own point, which the
	// shader takes for no turn to join.
	const last = (m - 1) * 3;
	const closed =
		m > 2 &&
		posSrc[0] === posSrc[last] &&
		posSrc[1] === posSrc[last + 1] &&
		posSrc[2] === posSrc[last + 2];
	arr.copyWithin(0, closed ? last : 3, closed ? last + 3 : 6);
	arr.copyWithin((m + 1) * 3, closed ? 6 : m * 3, closed ? 9 : (m + 1) * 3);
	if (turnSrc && m > 0) {
		const turns = instanced(geometry, 'turnStart');
		const t = turns.array as Float32Array;
		t.set(turnSrc.subarray(0, m), 1);
		t[0] = t[closed ? m - 1 : 1];
		t[m + 1] = t[closed ? 2 : m];
		uploadAll(turns);
	}
	const alphaArr = alphas.array as Float32Array;
	for (let i = 0; i < m; i++) {
		alphaArr[2 * i] = trailSrc[i];
		alphaArr[2 * i + 1] = fullSrc[i];
	}
	uploadAll(points);
	alphas.needsUpdate = true;
	// Each instance reads its end one point on, so the last point starts none.
	(geometry as InstancedBufferGeometry).instanceCount = Math.max(0, m - 1);
	// commitTrail empties the range for a line too short to draw.
	geometry.setDrawRange(0, CORNER_INDICES.length);
}

export function makeEmptyTrail(): Line | Mesh {
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new Float32BufferAttribute(new Float32Array(6), 3));
	geometry.setDrawRange(0, 0);
	// The frame loop writes trail uniforms on any visible trail, this one too.
	const line = new Line(geometry, makeTrailMaterial('#ffffff'));
	// Vertices are written focus-relative; the object itself never moves.
	line.matrixAutoUpdate = false;
	line.visible = false;
	line.renderOrder = TRAIL_RENDER_ORDER;
	return line;
}

/** Wrap pre-computed thin arrays into a `Line` with a shared trail material. */
export function buildThinLineFromArrays(
	posArr: Float32Array,
	trailAlphas: Float32Array,
	fullAlphas: Float32Array,
	total: number,
	color: string
): Line {
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new Float32BufferAttribute(posArr, 3));
	geometry.setAttribute('trailAlpha', new Float32BufferAttribute(trailAlphas, 1));
	geometry.setAttribute('fullAlpha', new Float32BufferAttribute(fullAlphas, 1));
	geometry.setAttribute(
		'turnAge',
		new Float32BufferAttribute(new Float32Array(posArr.length / 3), 1)
	);
	geometry.setDrawRange(0, total);
	const line = new Line(geometry, makeTrailMaterial(color));
	line.matrixAutoUpdate = false;
	line.renderOrder = TRAIL_RENDER_ORDER;
	return line;
}

/** A dashed fat line's length along itself to each of its `n` points. */
export function writeLineDistances(geometry: BufferGeometry, src: Float32Array, n: number): void {
	const distances = instanced(geometry, 'distStart');
	(distances.array as Float32Array).set(src.subarray(0, Math.min(n, distances.count)));
	distances.needsUpdate = true;
}

/** Wrap pre-computed thin arrays into a fat-line `Mesh`. `brightness` defaults
 *  to the shade orbit trails are drawn at, and `dash` to a solid line; see
 *  {@link makeFatTrailMaterial}. */
export function buildFatLineFromThin(
	capacity: number,
	posArr: Float32Array,
	trailAlphas: Float32Array,
	fullAlphas: Float32Array,
	total: number,
	color: string,
	lineWidth: number,
	brightness?: number,
	dash?: readonly [number, number]
): Mesh {
	const geometry = makeFatTrailGeometry(capacity);
	if (dash) setPointAttributes(geometry, ['distStart', 'distEnd'], capacity, 1);
	writeFatTrailVertices(geometry, posArr, trailAlphas, fullAlphas, total);
	const mesh = new Mesh(geometry, makeFatTrailMaterial(color, lineWidth, brightness, dash));
	mesh.matrixAutoUpdate = false;
	mesh.renderOrder = TRAIL_RENDER_ORDER;
	return mesh;
}

/**
 * Working arrays for per-frame trail refresh: live geometry attributes for
 * thin `Line`s, userData scratch for fat `Mesh`es (copied in by
 * {@link writeFatTrailVertices}). `capacity` is in points.
 */
export function getTrailWorkingArrays(line: Line | Mesh): {
	posArr: Float32Array;
	trailArr: Float32Array;
	fullArr: Float32Array;
	/** Each point's age in the material's per-vertex turn. */
	turnArr: Float32Array;
	capacity: number;
} {
	if (line.userData.isFatLine) {
		const posArr = line.userData.thinPositions as Float32Array;
		line.userData.thinTurnAges ??= new Float32Array(posArr.length / 3);
		return {
			posArr,
			trailArr: line.userData.thinTrailAlphas as Float32Array,
			fullArr: line.userData.thinFullAlphas as Float32Array,
			turnArr: line.userData.thinTurnAges as Float32Array,
			capacity: posArr.length / 3
		};
	}
	const posAttr = line.geometry.getAttribute('position');
	let turnAttr = line.geometry.getAttribute('turnAge');
	if (!turnAttr) {
		turnAttr = new Float32BufferAttribute(new Float32Array(posAttr.count), 1);
		line.geometry.setAttribute('turnAge', turnAttr);
	}
	return {
		posArr: posAttr.array as Float32Array,
		trailArr: line.geometry.getAttribute('trailAlpha').array as Float32Array,
		fullArr: line.geometry.getAttribute('fullAlpha').array as Float32Array,
		turnArr: turnAttr.array as Float32Array,
		capacity: posAttr.count
	};
}

/** For a line whose vertices the material turns one by one: their ages in
 *  that turn, and where the turn bends the line, its vertices as drawn, which
 *  the fade is spread along. */
export interface TurnedVertices {
	ages: Float32Array;
	drawn: Float32Array | null;
}

/**
 * Finish a trail refresh: compute alpha ramps, then write them into the fat
 * line or mark thin-line attrs dirty. `n < 2` draws nothing. `hidden` marks
 * the vertices of gaps, drawn with no alpha. `turned` goes up only where
 * given: no other line turns.
 */
export function commitTrail(
	line: Line | Mesh,
	posArr: Float32Array,
	trailArr: Float32Array,
	fullArr: Float32Array,
	n: number,
	isOpenCurve: boolean,
	useTrail: boolean,
	trailReach?: number,
	hidden?: Uint8Array,
	turned?: TurnedVertices
): void {
	if (n < 2) {
		line.geometry.setDrawRange(0, 0);
		if (!line.userData.isFatLine) uploadAll(positionOf(line));
		return;
	}
	writeTrailAlphas(
		fullArr.subarray(0, n) as Float32Array,
		trailArr.subarray(0, n) as Float32Array,
		turned?.drawn ?? posArr,
		isOpenCurve,
		useTrail,
		trailReach,
		hidden
	);
	uploadTrail(line, posArr, trailArr, fullArr, n, turned?.ages);
}

/** Upload a whole trail of `n ≥ 2` points whose alpha attributes are filled
 *  (or, for a line that fades along itself, their lengths along it), and
 *  their ages in the material's per-vertex turn where given. */
export function uploadTrail(
	line: Line | Mesh,
	posArr: Float32Array,
	trailArr: Float32Array,
	fullArr: Float32Array,
	n: number,
	ages?: Float32Array
): void {
	if (line.userData.isFatLine) {
		writeFatTrailVertices(line.geometry, posArr, trailArr, fullArr, n, ages);
		return;
	}
	line.geometry.setDrawRange(0, n);
	uploadAll(positionOf(line));
	line.geometry.getAttribute('trailAlpha').needsUpdate = true;
	line.geometry.getAttribute('fullAlpha').needsUpdate = true;
	const turns = line.geometry.getAttribute('turnAge') as BufferAttribute | undefined;
	if (ages && turns) uploadAll(turns);
}

type Uploaded = BufferAttribute | InstancedInterleavedBuffer;

/** Buffers with a whole upload still to go. */
const wholePending = new WeakSet<Uploaded>();

/** Upload a whole buffer, past any range {@link writeTrailPoints} set. */
function uploadAll(buf: Uploaded): void {
	buf.clearUpdateRanges();
	buf.needsUpdate = true;
	wholePending.add(buf);
	buf.onUpload(() => wholePending.delete(buf));
}

/** Upload `count` floats of a buffer from `start`, unless all of it goes up. */
function uploadRange(buf: Uploaded, start: number, count: number): void {
	if (!wholePending.has(buf)) buf.addUpdateRange(start, count);
	buf.needsUpdate = true;
}

/** Give a trail room for `capacity` points. Its working arrays start empty. */
export function resizeTrail(line: Line | Mesh, capacity: number): void {
	const old = line.geometry;
	if (line.userData.isFatLine) {
		line.geometry = makeFatTrailGeometry(capacity);
		line.userData.thinPositions = new Float32Array(capacity * 3);
		line.userData.thinTrailAlphas = new Float32Array(capacity);
		line.userData.thinFullAlphas = new Float32Array(capacity);
		line.userData.thinTurnAges = new Float32Array(capacity);
	} else {
		const geometry = new BufferGeometry();
		geometry.setAttribute(
			'position',
			new Float32BufferAttribute(new Float32Array(capacity * 3), 3)
		);
		geometry.setAttribute('trailAlpha', new Float32BufferAttribute(new Float32Array(capacity), 1));
		geometry.setAttribute('fullAlpha', new Float32BufferAttribute(new Float32Array(capacity), 1));
		geometry.setAttribute('turnAge', new Float32BufferAttribute(new Float32Array(capacity), 1));
		geometry.setDrawRange(0, 0);
		line.geometry = geometry;
	}
	old.dispose();
}

function positionOf(line: Line | Mesh): BufferAttribute {
	return line.geometry.getAttribute('position') as BufferAttribute;
}

/** Write `points` points of a trail of `n` from point `from` (the head, and
 *  a hidden copy of it where a gap follows; or the tip), which move each
 *  frame while the rest holds, and their ages in `turnArr` where given. Only
 *  those go up, unless a whole write is still to go up. */
export function writeTrailPoints(
	line: Line | Mesh,
	posArr: Float32Array,
	from: number,
	points: number,
	n: number,
	turnArr?: Float32Array
): void {
	const to = from + points;
	if (line.userData.isFatLine) {
		const buf = instanced(line.geometry, 'segStart');
		const arr = buf.array as Float32Array;
		// The point past each end is the end itself: an open end.
		const lo = from === 0 ? 0 : from + 1;
		const hi = to === n ? n + 2 : to + 1;
		for (let k = lo; k < hi; k++) {
			const src = 3 * Math.min(Math.max(k - 1, 0), n - 1);
			for (let c = 0; c < 3; c++) arr[3 * k + c] = posArr[src + c];
		}
		uploadRange(buf, 3 * lo, 3 * (hi - lo));
		if (turnArr) {
			const turns = instanced(line.geometry, 'turnStart');
			const t = turns.array as Float32Array;
			for (let k = lo; k < hi; k++) t[k] = turnArr[Math.min(Math.max(k - 1, 0), n - 1)];
			uploadRange(turns, lo, hi - lo);
		}
		return;
	}
	uploadRange(positionOf(line), 3 * from, 3 * points);
	const turns = line.geometry.getAttribute('turnAge') as BufferAttribute | undefined;
	if (turnArr && turns) uploadRange(turns, from, points);
}
