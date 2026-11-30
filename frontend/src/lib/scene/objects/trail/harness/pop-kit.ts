/**
 * Play over real data with the pop invariant ({@link checkPop}) and the
 * whole-trail move invariant ({@link checkMove}) checked between every two
 * frames, and the fade ({@link checkFade}) on every frame.
 */

import {
	checkFade,
	checkMove,
	checkPop,
	describe as say,
	drawnTo,
	HANDOVER_RATE,
	POP_DAYS,
	type Violation
} from './oracle';
import { readProbeTrail, type ProbeTrail } from './probe-trail-harness';
import { anyRecordTruth, fmtJd, radii } from './data-kit';
import { kmToScene } from '#lib/math/units.ts';
import type { TrailWorld } from './world';

export interface PlayResult {
	frames: number;
	/** Frames that drew a trail: a play with none checks nothing. */
	drawn: number;
	pops: string[];
	/** Frames where the drawn trail moved as a whole ({@link checkMove}). */
	moves: string[];
	/** Frames whose fade does not follow the drawn line ({@link checkFade}). */
	fades: string[];
	/** Shortest and longest span drawn, days. */
	least: number;
	most: number;
}

/** Days from the head back to the oldest vertex. */
export const spanOf = (t: ProbeTrail): number => t.jd - t.verts[t.verts.length - 1].jd;

/**
 * Play `world` from `from` to `to` in steps of `step` days (backwards for a
 * negative step), each frame settled, and list the pops and whole-trail moves
 * of `id`'s trail. Each is narrowed by halving to under `narrowTo` days of
 * clock (a millisecond: an end that closes a revolution can move a day of
 * data in seconds, smoothly), where it must stay one. Pops are checked under
 * forward play only. Between two frames of a trail part way into a Lagrange
 * one, its oldest end may not move faster than {@link HANDOVER_RATE} times
 * the clock over the frame, however smoothly: a pop too. Where the share
 * reaches or leaves 1, or the Lagrange flag flips at 1, in either direction
 * of play, the oldest end may not jump: narrowed to that date, it moves no
 * more than that rate.
 */
export async function playPops(
	world: TrailWorld,
	id: string,
	from: number,
	to: number,
	step: number,
	narrowTo = 1e-3 / 86400,
	/** Where the craft has data in a frame; the export's index by default. */
	dataIn?: (frame: string) => (jd: number) => boolean
): Promise<PlayResult> {
	const out: PlayResult = {
		frames: 0,
		drawn: 0,
		pops: [],
		moves: [],
		fades: [],
		least: Infinity,
		most: 0
	};
	const truths = new Map<string, (jd: number) => boolean>();
	const hasData = (frame: string) => {
		if (dataIn) return dataIn(frame);
		let f = truths.get(frame);
		if (!f) {
			const truth = anyRecordTruth(id, frame);
			truths.set(frame, (f = (jd) => truth(jd) !== null));
		}
		return f;
	};
	const at = async (jd: number) => {
		await world.settledFrame(jd);
		out.frames++;
		const t = readProbeTrail(world, id);
		return t && t.verts.length >= 2 ? t : null;
	};
	const note = (t: ProbeTrail | null) => {
		if (!t) return;
		const fade = checkFade(t);
		if (fade) out.fades.push(`${fmtJd(t.jd)} ${say(fade)}`);
		out.drawn++;
		out.least = Math.min(out.least, spanOf(t));
		out.most = Math.max(out.most, spanOf(t));
	};
	/** The violation between two frames in clock order, narrowed by halving. */
	const narrow = async (
		lo: ProbeTrail,
		hi: ProbeTrail,
		check: (a: ProbeTrail, b: ProbeTrail) => Violation | null
	): Promise<string | null> => {
		let last = check(lo, hi);
		if (!last) return null;
		// A pop stays one at a finer step; a fast but continuous move does not.
		while (last && Math.abs(hi.jd - lo.jd) > narrowTo) {
			const m = await at((lo.jd + hi.jd) / 2);
			if (!m) last = null;
			else {
				const a = check(lo, m);
				const b = a ? null : check(m, hi);
				if (a) [hi, last] = [m, a];
				else if (b) [lo, last] = [m, b];
				else last = null;
			}
		}
		if (!last) return null;
		const flag = hi.lagrange !== lo.lagrange ? ' (Lagrange flag changes)' : '';
		return `${fmtJd(hi.jd)} ${say(last)}${flag}`;
	};
	const pop = (a: ProbeTrail, b: ProbeTrail) => checkPop(a, b, hasData(b.frameKey));
	const blending = (t: ProbeTrail) => t.share > 0 && t.share < 1;
	const handover = (a: ProbeTrail, b: ProbeTrail) =>
		blending(a) && blending(b) ? checkPop(a, b, hasData(b.frameKey), HANDOVER_RATE) : null;
	const oldestEnd = (t: ProbeTrail) => t.verts[drawnTo(t) - 1].jd;
	/** Where the share reaches or leaves 1, or the Lagrange flag flips at a
	 *  share of 1, narrowed to `narrowTo`: the blend must meet the Lagrange
	 *  reach there, so the oldest end does not jump. */
	const side = (t: ProbeTrail) => (t.share === 1 ? (t.lagrange ? 2 : 1) : 0);
	const atOne = async (lo: ProbeTrail, hi: ProbeTrail): Promise<string | null> => {
		if (lo.frameKey !== hi.frameKey || side(lo) === side(hi)) return null;
		const was = side(lo);
		while (Math.abs(hi.jd - lo.jd) > narrowTo) {
			const m = await at((lo.jd + hi.jd) / 2);
			if (!m || m.frameKey !== lo.frameKey) return null;
			if (side(m) === was) lo = m;
			else hi = m;
		}
		const moved = oldestEnd(hi) - oldestEnd(lo);
		const allowed = HANDOVER_RATE * Math.abs(hi.jd - lo.jd) + POP_DAYS;
		if (!(Math.abs(moved) > allowed)) return null;
		const flag = (t: ProbeTrail) => `${t.share.toFixed(4)}${t.lagrange ? ' L' : ''}`;
		return `${fmtJd(hi.jd)} oldest end ${moved.toFixed(3)} d as the share goes ${flag(lo)} → ${flag(hi)} (allowed ${allowed.toFixed(3)} d)`;
	};
	const move = (a: ProbeTrail, b: ProbeTrail) => {
		const naif = Number(b.frameKey.slice(b.frameKey.indexOf('-') + 1));
		return checkMove(a, b, kmToScene(radii.get(naif) ?? 0));
	};
	let prev = await at(from);
	note(prev);
	// Never past `to`.
	const n = Math.floor((to - from) / step + 1e-9);
	for (let k = 1; k <= n; k++) {
		const jd = from + k * step;
		const cur = await at(jd);
		note(cur);
		if (prev && cur) {
			const h = step > 0 ? handover(prev, cur) : null;
			if (h) out.pops.push(`${fmtJd(cur.jd)} ${say(h)} (handover)`);
			const one = await atOne(prev, cur);
			if (one) out.pops.push(`${one} (handover end)`);
			const p = step > 0 ? await narrow(prev, cur, pop) : null;
			const m = await narrow(prev, cur, move);
			if (p) out.pops.push(p);
			if (m) out.moves.push(m);
			if (p || m || side(prev) !== side(cur)) await world.settledFrame(jd);
		}
		prev = cur;
	}
	return out;
}
