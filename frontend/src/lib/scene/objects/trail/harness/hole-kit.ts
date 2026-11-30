/**
 * Real data with a hole made in it: one sub-chunk of a craft served
 * uncoverable, so the hole rule meets a real path where the export has none.
 */

import { PROBE_METHOD_UNCOVERABLE } from '#lib/fetch/position/format.ts';
import { turns } from './oracle';
import { FAR, fixedBodies } from './data-kit';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from './probe-trail-harness';
import type { ChunkSource } from './world';

/** `src` with the sub-chunk of `id` that holds `et` uncoverable, or every
 *  one that overlaps `[et, untilEt)`. Notes the hole's ends in `hole`. */
export function withHole(
	src: ChunkSource,
	id: string,
	et: number,
	hole: [number, number],
	untilEt = et
): ChunkSource {
	const done = new Map<string, ReturnType<ChunkSource['chunk']>>();
	const hit = (s: number, e: number) => (untilEt > et ? s < untilEt && e > et : s <= et && et < e);
	return {
		params: src.params,
		chunk(zone, idx) {
			const key = `${zone}:${idx}`;
			if (done.has(key)) return done.get(key);
			const chunk = src.chunk(zone, idx);
			let res = chunk;
			if (chunk) {
				const probes = chunk.probes.map((p) => {
					if (p.id !== id) return p;
					let subChunks = p.subChunks;
					for (let k = 0; k < p.subChunks.length; k++) {
						if (!hit(p.subStartEt[k], p.subEndEt[k])) continue;
						if (subChunks === p.subChunks) subChunks = p.subChunks.slice();
						subChunks[k] = { method: PROBE_METHOD_UNCOVERABLE };
						hole[0] = Number.isNaN(hole[0]) ? p.subStartEt[k] : Math.min(hole[0], p.subStartEt[k]);
						hole[1] = Number.isNaN(hole[1]) ? p.subEndEt[k] : Math.max(hole[1], p.subEndEt[k]);
					}
					return subChunks === p.subChunks ? p : { ...p, subChunks };
				});
				res = { ...chunk, probes };
			}
			done.set(key, res);
			return res;
		}
	};
}

function drawnDays(trail: ProbeTrail): number {
	let d = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (!trail.breaks.includes(i)) d += Math.abs(trail.verts[i].jd - trail.verts[i + 1].jd);
	}
	return d;
}

interface Peek {
	walked: {
		legs: Map<number, { closed: boolean }>;
		last: { reach: { closed: boolean } } | null;
	} | null;
}

export async function readAt(src: ChunkSource, id: string, sys: string | null, jd: number) {
	const world = await openTrailWorld(src, fixedBodies(), FAR, jd, {
		activeSystemId: sys,
		focusedId: id,
		visible: false
	});
	const line = world.bodyObjects.get(id)?.trail;
	if (line) line.visible = true;
	await world.settledFrame(jd);
	const trail = readProbeTrail(world, id);
	const body = world.bodyObjects.get(id)?.body;
	if (!trail || !body || trail.verts.length < 2) return null;
	const peek = body.probeTrail as unknown as Peek;
	const legs = peek.walked
		? [...peek.walked.legs.entries()]
				.sort((a, b) => a[0] - b[0])
				.map(([, l]) => (l.closed ? 'orbit' : 'open'))
		: [];
	return {
		frame: trail.frameKey,
		legs,
		closed: peek.walked?.last?.reach.closed ?? false,
		n: trail.verts.length,
		breaks: trail.breaks.length,
		span: jd - trail.verts[trail.verts.length - 1].jd,
		drawn: drawnDays(trail),
		turns: turns(trail),
		lagrange: trail.lagrange,
		share: trail.share
	};
}
