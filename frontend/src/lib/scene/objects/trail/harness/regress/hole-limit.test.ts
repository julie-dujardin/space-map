/**
 * Under forward play the oldest end of a trail never steps back, and a
 * closed orbit draws one revolution: the span is a continuous function of
 * the date.
 *
 * The data: a 20-day Mars orbit (30-day chunks, so the limit is 1.5
 * revolutions back) with one uncoverable 1-day sub-chunk. The head plays on
 * from just past the hole, while the limit moves over the leg older than the
 * hole: what that leg is must not change as the limit cuts it.
 *
 * Invariants: the oldest drawn date under forward play (REWRITE, Window:
 * "its oldest end never steps back under forward play"), and one turn drawn.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { turns } from '../oracle';
import { UNCOVERABLE, buildChunks, keplerSub, tdbJdToEt, type Conic } from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const PERIOD_DAYS = 20;
const mu = GM.get(499)!;
const a = Math.cbrt(mu * ((PERIOD_DAYS * 86400) / (2 * Math.PI)) ** 2);
const orbit: Conic = {
	qKm: a * 0.7,
	e: 0.3,
	iDeg: 35,
	omDeg: 40,
	wDeg: 60,
	tPeriEt: tdbJdToEt(START + 3.1),
	mu
};
/** The uncoverable day ends here. */
const HOLE_END = START + 100;
const zone = ZONES.mars.name;
const holeEt = tdbJdToEt(HOLE_END);
const data = buildChunks(
	[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone,
			id: PROBE,
			fromJd: START,
			toJd: START + 240,
			sub: (s) => (Math.abs(s + 86400 - holeEt) < 1 ? UNCOVERABLE : keplerSub(orbit, s))
		}
	]
);

describe('a closed orbit playing on past a hole', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});
	const camera: Camera = {
		around: 'naif-499',
		eye: kmScene([0, -a, 3 * a]),
		target: [0, 0, 0],
		fovDeg: 50,
		heightPx: 1080
	};

	it('never steps its oldest end back, and draws one turn', { timeout: 300_000 }, async () => {
		let jd = utc(HOLE_END + 2.3);
		const world = await openTrailWorld(data, FIXED, camera, jd, {
			activeSystemId: 'naif-4',
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		let prev = readProbeTrail(world, PROBE)!;
		const back: string[] = [];
		let worstTurns = 0;
		let worstAt = 0;
		const over: number[] = [];
		// A quarter of a day per frame, to day 24 past the hole.
		for (let k = 0; k < 88; k++) {
			jd += 0.25;
			await world.settledFrame(jd);
			const cur = readProbeTrail(world, PROBE)!;
			const o0 = prev.verts[prev.verts.length - 1].jd;
			const o1 = cur.verts[cur.verts.length - 1].jd;
			const day = jd - utc(HOLE_END);
			// A grid step of slack: the tail is a grid point.
			if (o1 < o0 - 0.5) {
				back.push(
					`day ${day.toFixed(2)} past the hole: oldest end ${(prev.jd - o0).toFixed(2)} -> ${(cur.jd - o1).toFixed(2)} d back, ${turns(prev).toFixed(2)} -> ${turns(cur).toFixed(2)} turns`
				);
			}
			if (turns(cur) > 1.1) over.push(day);
			if (turns(cur) > worstTurns) {
				worstTurns = turns(cur);
				worstAt = day;
			}
			prev = cur;
		}
		process.stdout.write(
			`[hole-limit] ${back.length} frames step the oldest end back: ${back.join('; ')}; most turns drawn ${worstTurns.toFixed(2)} on day ${worstAt.toFixed(2)} past the hole; over 1.1 turns on ${over.length} frames, days ${over.length ? `${over[0].toFixed(2)} to ${over[over.length - 1].toFixed(2)}` : '-'}\n`
		);
		expect.soft(back, 'frames whose oldest end steps back under forward play').toEqual([]);
		expect.soft(worstTurns, 'most turns drawn of a closed orbit').toBeLessThan(1.05);
	});
});
