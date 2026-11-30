/**
 * Adapter between the probe trail harness and the trail code under test. The
 * harness reads probe trails only through this module, so a rewrite of the
 * trail code reimplements these functions and nothing else:
 *
 * - {@link attachProbeTrails}: build the probe bodies and their trail objects,
 *   as a scene load does.
 * - {@link readProbeTrail}: what the trail draws, as vertices with their
 *   dates, in the frame of the probe's parent, with the breaks between them.
 * - {@link redrawUngated}: the same, from a rewrite that skips the gate.
 * - {@link detachTrail}: the probe with no trail at all, for the I8 baseline.
 * - {@link probeTrailVertices}: one-call entry point over a fresh world.
 *
 * This version drives the on-demand trail: `ChunkLoader.processProbes` gives
 * each probe body a `ProbeTrail`, `makeTrail` builds its line, and the line
 * keeps the date of each vertex it drew. A gap is drawn as two hidden
 * vertices; the reading folds them into a break, unless a hidden vertex sits
 * off the drawn one beside it: the segment between them is drawn (fading),
 * and is read as drawn.
 */

import type { Line, Mesh, ShaderMaterial, Vector3 } from 'three';
import { ChunkLoader } from '#lib/fetch/position/chunk.ts';
import { jdToDate } from '#lib/time/jd.ts';
import { makeTrail } from '#lib/scene/objects/trail/builder.ts';
import { getTrailWorkingArrays } from '#lib/scene/objects/trail/geometry.ts';
import { FULL_TRAIL_ALPHA } from '#lib/scene/objects/trail/points.ts';
import {
	drawnTurn,
	layoutWindow,
	trailRequest,
	turnOut,
	turnVertex,
	type ProbeLineState
} from '#lib/scene/objects/trail/probe-line.ts';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import { ProbeTrail as ProbeTrailWindow } from '#lib/fetch/position/probes/trail.ts';
import type { PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';
import { TrailWorld, type Camera, type ChunkSource, type FixedBody } from './world';
import type { Vec3 } from './synthetic';

/** One drawn vertex: its date (UTC JD) and its place relative to the frame
 *  centre at the current date, in scene units, in the drawn frame. */
export interface TrailVertex {
	jd: number;
	pos: Vec3;
	/** Distance from the basis it was written against, scene units: its
	 *  float32 rounding scales with it. 0 for a float64 vertex. */
	w?: number;
	/** On the extrapolated piece of an escape trail, not on data. */
	model?: boolean;
}

export interface ProbeTrail {
	/** The body the trail is drawn about (the probe's parent this frame). */
	frameKey: string;
	jd: number;
	/** Newest first. `verts[0]` is the head. */
	verts: TrailVertex[];
	/** Indices `i` where the segment `verts[i]`–`verts[i + 1]` is not drawn. */
	breaks: number[];
	/** The probe's rendered place, relative to the frame centre. */
	body: Vec3 | null;
	/** The placer's Lagrange flag. */
	lagrange: boolean;
	/** Share of the turn into the frame co-rotating with the Sun–Earth line
	 *  the trail is drawn with: each vertex turned by that share of the line's
	 *  turn since its date. */
	share: number;
	/** Base tolerance as a multiple of its own. */
	scale: number;
	/** Camera tolerance as a multiple of the one asked. */
	viewScale: number;
	/** The drawn vertices, head first, in the drawn frame, with the
	 *  full-trail alpha the material gives them this frame: what the fade
	 *  ramp is spread over. Absent for an ungated redraw. */
	ramp?: RampVertex[];
}

export interface RampVertex {
	jd: number;
	pos: Vec3;
	alpha: number;
	/** The end of a gap, drawn with no alpha. */
	hidden: boolean;
}

/** Build the probe bodies of the store at `jd` and their trails, shown or not. */
export function attachProbeTrails(world: TrailWorld, jd: number, visible: boolean): void {
	const loader = new ChunkLoader(null);
	for (const body of loader.processProbes(world.store, jdToDate(jd), new Map())) {
		const line = makeTrail(body, '#ffffff', [0, 0, 0], jd);
		line.visible = visible;
		world.addProbe(body, line);
	}
}

/** Take the trail away from a probe: the world then places it and nothing more. */
export function detachTrail(world: TrailWorld, probeId: string): void {
	const bo = world.bodyObjects.get(probeId);
	if (!bo) return;
	bo.body.probeTrail = undefined;
	bo.trail = null;
}

/** Open a world at `jd` with every chunk around it loaded and the probe
 *  trails built. */
export async function openTrailWorld(
	data: ChunkSource,
	fixed: FixedBody[],
	camera: Camera,
	jd: number,
	opts: {
		visible?: boolean;
		activeSystemId?: string | null;
		focusedId?: string;
		rides?: PassengerGraft[];
	} = {}
): Promise<TrailWorld> {
	const world = new TrailWorld(data, fixed, camera);
	for (const ride of opts.rides ?? []) world.store.registerCarried(ride);
	world.activeSystemId = opts.activeSystemId ?? null;
	await world.store.load(jd);
	await world.settle();
	attachProbeTrails(world, jd, opts.visible ?? true);
	world.focusedId = opts.focusedId;
	return world;
}

/** Fold drawn vertices into a polyline with breaks. A gap is a hidden pair:
 *  the segment from the vertex before it into the first, and from the second
 *  to the vertex after, fade out and in; they draw nothing only where the
 *  hidden vertex sits on its drawn neighbour. Anywhere else the hidden vertex
 *  is read as a vertex of a drawn segment. */
function fold(
	world: TrailWorld,
	body: PositionedBody,
	count: number,
	at: (k: number) => TrailVertex & { hidden: boolean },
	scales: { scale: number; viewScale: number } | undefined,
	share: number,
	ramp?: RampVertex[]
): ProbeTrail {
	const verts: TrailVertex[] = [];
	const breaks: number[] = [];
	const vertex = (v: TrailVertex) => ({ jd: v.jd, pos: v.pos, w: v.w, model: v.model });
	const apart = (a: TrailVertex, b: TrailVertex) =>
		Math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1], a.pos[2] - b.pos[2]) >
		FLOAT32_SHARE * ((a.w ?? 0) + (b.w ?? 0)) + 1e-15;
	for (let k = 0; k < count; k++) {
		const v = at(k);
		if (!v.hidden) {
			verts.push(vertex(v));
			continue;
		}
		const w = k + 1 < count ? at(k + 1) : null;
		const prev = verts[verts.length - 1];
		if (prev && apart(prev, v)) verts.push(vertex(v));
		if (verts.length > 0 && breaks[breaks.length - 1] !== verts.length - 1) {
			breaks.push(verts.length - 1);
		}
		if (w?.hidden) {
			const next = k + 2 < count ? at(k + 2) : null;
			if (next && !next.hidden && apart(w, next)) verts.push(vertex(w));
			k++;
		}
	}
	const head = body.position;
	const oc = body.orbitCenter;
	return {
		frameKey: body.data.parentId,
		jd: world.jd,
		verts,
		breaks,
		body: head && oc ? [head[0] - oc[0], head[1] - oc[1], head[2] - oc[2]] : null,
		lagrange: body.lagrangeTrail ?? false,
		share,
		scale: scales?.scale ?? 1,
		viewScale: scales?.viewScale ?? 1,
		ramp
	};
}

/** float32 rounding of a written vertex as a share of its distance from the
 *  origin it was written against, with a margin. */
const FLOAT32_SHARE = 2 ** -22;

/** What the trail of `probeId` draws now. Null when it has no trail object. */
export function readProbeTrail(world: TrailWorld, probeId: string): ProbeTrail | null {
	const bo = world.bodyObjects.get(probeId);
	const line = bo?.trail;
	if (!bo || !line || !bo.body.probeTrail) return null;
	return readLine(world, bo.body, line);
}

function readLine(world: TrailWorld, body: PositionedBody, line: Line | Mesh): ProbeTrail {
	const st = line.userData.probeLine as ProbeLineState;
	const basis = world.focus.focusTruePos;
	const oc = body.orbitCenter;
	const { posArr, turnArr, trailArr, fullArr } = getTrailWorkingArrays(line);
	const count = oc && st.count >= 2 ? st.count : 0;
	const pivot: Vec3 = [-st.writeOff[0], -st.writeOff[1], -st.writeOff[2]];
	// Drawn place relative to the basis: the turned vertex plus the drift.
	const off: Vec3 = oc
		? [oc[0] - basis[0] - st.drift.x, oc[1] - basis[1] - st.drift.y, oc[2] - basis[2] - st.drift.z]
		: [0, 0, 0];
	const drawn = (k: number): Vec3 => {
		const v: Vec3 = [posArr[k * 3], posArr[k * 3 + 1], posArr[k * 3 + 2]];
		turnVertex(st.perAge, turnArr[k], pivot, v);
		turnOut(st.turn, v);
		return [v[0] - off[0], v[1] - off[1], v[2] - off[2]];
	};
	// As the material reads it: a line that fades along itself carries each
	// vertex's length along it and whether it is drawn.
	const material = line.material as ShaderMaterial;
	const along = material.defines?.ALONG_FADE !== undefined;
	const ends = material.uniforms?.uAlong?.value as Vector3 | undefined;
	const alpha = (k: number): number => {
		if (!along || !ends) return fullArr[k];
		const share = Math.min(
			1,
			Math.max(0, (trailArr[k] - ends.x) / Math.max(ends.y - ends.x, 1e-30))
		);
		return fullArr[k] * Math.fround(FULL_TRAIL_ALPHA) * (1 - share);
	};
	const ramp: RampVertex[] = [];
	for (let k = 0; k < count; k++) {
		ramp.push({ jd: st.jds[k], pos: drawn(k), alpha: alpha(k), hidden: st.hidden[k] === 1 });
	}
	return fold(
		world,
		body,
		count,
		(k) => ({
			jd: st.jds[k],
			pos: drawn(k),
			w: Math.hypot(posArr[k * 3], posArr[k * 3 + 1], posArr[k * 3 + 2]),
			model: k >= st.modelFrom,
			hidden: st.hidden[k] === 1
		}),
		st.window ?? undefined,
		body.probeTrail?.turnShare() ?? 0,
		count > 0 ? ramp : undefined
	);
}

/** What a rewrite with no gate and no kept state would draw now: a new
 *  trail object over the same store. The drawn line and its trail are left
 *  as they were. */
export function redrawUngated(world: TrailWorld, probeId: string): ProbeTrail | null {
	const bo = world.bodyObjects.get(probeId);
	const line = bo?.trail;
	if (!bo || !line || !bo.body.probeTrail || !line.visible) return null;
	const trail = new ProbeTrailWindow(probeId, world.store);
	const basis = world.focus.focusTruePos;
	const req = trailRequest(bo.body, basis, world.jd, world.trailView(world.jd, basis));
	const win = req && trail.window(req);
	const out: (TrailVertex & { hidden: boolean })[] = [];
	const share = trail.turnShare();
	if (req && win) {
		const turning = req.lagrange || req.envelope !== undefined;
		const lonAt = turning ? earthHeliocentric(req.jd).lon : 0;
		const turn = turning
			? drawnTurn(req.lagrange, share, lonAt, req.jd)
			: { angle: 0, perAge: 0, lon: NaN };
		layoutWindow(
			win,
			req.head,
			req.jd,
			req.lagrange,
			(x, y, z, jd, hidden, model) => {
				const pos: Vec3 = [x, y, z];
				const age = turning ? lonAt - earthHeliocentric(jd).lon : 0;
				turnVertex(turn.perAge, age, [0, 0, 0], pos);
				turnOut(turn.angle, pos);
				out.push({ jd, pos, hidden, model });
			},
			trail.tip()
		);
	}
	return fold(
		world,
		bo.body,
		out.length >= 2 ? out.length : 0,
		(k) => out[k],
		win ?? undefined,
		share
	);
}

/** The trail of `probeId` at `jd` over a fresh world, after `history` (a list
 *  of frame dates) when one is given. `activeSystemId` picks the zone the
 *  scene prefers, which is how the frame is chosen. */
export async function probeTrailVertices(
	data: ChunkSource,
	fixed: FixedBody[],
	probeId: string,
	activeSystemId: string | null,
	jd: number,
	camera: Camera,
	history?: number[],
	focusedId?: string,
	rides?: PassengerGraft[]
): Promise<{ trail: ProbeTrail | null; world: TrailWorld }> {
	const first = history && history.length > 0 ? history[0] : jd;
	const world = await openTrailWorld(data, fixed, camera, first, {
		activeSystemId,
		focusedId: focusedId ?? probeId,
		rides
	});
	for (const t of history ?? []) await world.frame(t);
	await world.settledFrame(jd);
	return { trail: readProbeTrail(world, probeId), world };
}
