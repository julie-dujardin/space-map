/**
 * A window whose start lies within EDGE_MARGIN_S of a sub-chunk edge, on the
 * older side, reads the older piece at that edge: its edge sample and the grid
 * point before it, as a start a little older would. The piece still joins
 * the newer one, and the bounds the window holds within stop at the edge, so
 * under reverse play at 1x (or paused) the trail is what a rewrite draws on
 * every frame as its start passes the edge.
 *
 * Invariants I6 / I9: the drawn trail is what a rewrite over the same store
 * draws at the same date and camera.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { FIXED, GM, START, ZONES, scenarios, utc, type Scenario } from '../scenarios';
import { buildChunks, keplerSub, tdbJdToEt, type Conic } from '../synthetic';
import {
	openTrailWorld,
	readProbeTrail,
	redrawUngated,
	type ProbeTrail
} from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector, sameTrail } from '../oracle';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const FRAME = 1 / 86400 / 60;
const PROBE = 'probe-1001';
const ZONE_LIST = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];

/** A heliocentric cruise on Kepler sub-chunks (7 days): its trail spans one
 *  364-day chunk, so its start crosses a sub-chunk edge when its head does. */
function cruise(): Scenario {
	const conic: Conic = {
		qKm: 1.6 * AU_KM,
		e: 0.3,
		iDeg: 5,
		omDeg: 70,
		wDeg: 150,
		tPeriEt: tdbJdToEt(START + 200),
		mu: GM.get(10)!
	};
	const data = buildChunks(
		[ZONES.inter],
		[
			{
				zone: ZONES.inter.name,
				id: PROBE,
				fromJd: START,
				toJd: START + 728,
				sub: (st) => keplerSub(conic, st)
			}
		]
	);
	const helio = scenarios().find((x) => x.name === 'helio')!;
	return { ...helio, name: 'cruise', data, probeId: PROBE };
}

/** A Mars orbiter on 1-day Kepler sub-chunks with a 300-day period: open,
 *  so it spans one 30-day chunk. */
function slowMars(): Scenario {
	const mu = GM.get(499)!;
	const e = 0.2;
	const a = Math.cbrt(mu * ((300 * 86400) / (2 * Math.PI)) ** 2);
	const conic: Conic = {
		qKm: a * (1 - e),
		e,
		iDeg: 40,
		omDeg: 20,
		wDeg: 80,
		tPeriEt: tdbJdToEt(START + 3.3),
		mu
	};
	const data = buildChunks(ZONE_LIST, [
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 360,
			sub: (s) => keplerSub(conic, s)
		}
	]);
	const base = scenarios().find((x) => x.name === 'ellipse')!;
	const camera: Camera = {
		...base.camera,
		eye: base.camera.eye.map((x) => (x * a) / 3790) as [number, number, number]
	};
	return { ...base, name: 'slow-mars', data, probeId: PROBE, activeSystemId: null, camera };
}

function firstDiff(a: ProbeTrail, b: ProbeTrail): string {
	const n = Math.min(a.verts.length, b.verts.length);
	for (let i = 0; i < n; i++) {
		if (a.verts[i].jd !== b.verts[i].jd) {
			return `vertex ${i} of ${a.verts.length}/${b.verts.length}: ${(a.jd - a.verts[i].jd).toFixed(6)} vs ${(b.jd - b.verts[i].jd).toFixed(6)} d back; breaks [${a.breaks.slice(0, 6)}] vs [${b.breaks.slice(0, 6)}]`;
		}
	}
	return `same dates to vertex ${n}; breaks [${a.breaks.slice(0, 6)}] vs [${b.breaks.slice(0, 6)}]`;
}

/** Reverse play at 1x from just after a sub-chunk edge: `phase` is where the
 *  first frame past the edge lands, as a share of a frame. Then on at
 *  `coast` days a frame. Frames whose drawn trail is not a rewrite's. */
async function reverseOver(s: Scenario, edgeDay: number, phase: number, coast: number) {
	const edge = utc(START + edgeDay);
	let jd = edge + (20 - phase) * FRAME;
	const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
	await world.settledFrame(jd);
	await world.settledFrame(jd);
	let differ = 0;
	let worst = 0;
	let note = '';
	const step = async (per: number) => {
		jd -= per;
		await world.frame(jd);
		const drawn = readProbeTrail(world, s.probeId)!;
		const fresh = redrawUngated(world, s.probeId)!;
		if (sameTrail(drawn, fresh)) return;
		differ++;
		const px = polylineGapPx(
			drawn,
			fresh,
			projector(world.camera, cameraOffset(world, drawn.frameKey))
		);
		if (px >= worst) [worst, note] = [px, firstDiff(drawn, fresh)];
	};
	for (let k = 0; k < 120; k++) await step(FRAME);
	for (let k = 0; k < 240; k++) await step(coast);
	return { differ, worst, note };
}

describe('a window start on a sub-chunk edge, reverse play at 1x', () => {
	const cases: [string, () => Scenario, number, number][] = [
		['heliocentric cruise (Kepler, 7-day sub-chunks)', cruise, 364 + 70, 1 / 24],
		['open orbit at Mars (Kepler, 1-day sub-chunks)', slowMars, 74, 1 / 1440]
	];
	it.each(cases)('%s', { timeout: 300_000 }, async (name, make, edgeDay, coast) => {
		const s = make();
		const stale: string[] = [];
		for (let p = 0; p < 10; p++) {
			const r = await reverseOver(s, edgeDay, (p + 0.5) / 10, coast);
			if (r.differ > 0)
				stale.push(`phase ${p}: ${r.differ} frames, ${r.worst.toFixed(2)} px, ${r.note}`);
		}
		process.stdout.write(
			`[tail-edge ${name}] ${stale.length} of 10 frame phases stale ${stale.slice(0, 2).join('; ')}\n`
		);
		expect(stale, 'frame phases that draw a window a rewrite would not').toEqual([]);
	});
});
