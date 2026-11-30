/**
 * A short hole in a closed orbit's data does not double its loop. The angle
 * swept across a hole is unknown, but the leg past it sweeps a full turn by
 * itself, so the turn goes on across the hole and closes where it would
 * without it: the trail is one revolution, less the hole. Starting the turn
 * again at the hole would draw the part after it and a whole loop before.
 *
 * The data: a 2-day Mars orbit with a 1 s seam between two sub-chunks, or one
 * uncoverable 1-day sub-chunk, half a day before the head.
 *
 * Invariant I5 over the revolution the oracle reads (the same rule over the
 * dense truth), and one turn drawn.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { KeplerDriftElts } from '#lib/fetch/position/probes/parse.ts';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import {
	checkCoverage,
	describe as say,
	revolutionDays,
	truthInFrame,
	turns,
	worst
} from '../oracle';
import {
	UNCOVERABLE,
	buildChunks,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type SyntheticData
} from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const PERIOD_DAYS = 2;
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
/** The hole ends here, half a day before the head. */
const HOLE_END = START + 20;
const HEAD = HOLE_END + 0.5;
const zone = ZONES.mars.name;

function orbitData(hole: 'seam' | 'uncoverable'): SyntheticData {
	const holeEt = tdbJdToEt(HOLE_END);
	const data = buildChunks(
		[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
		[
			{
				zone,
				id: PROBE,
				fromJd: START,
				toJd: START + 29,
				sub: (s) =>
					hole === 'uncoverable' && Math.abs(s + 86400 - holeEt) < 1
						? UNCOVERABLE
						: keplerSub(orbit, s)
			}
		]
	);
	if (hole === 'seam') {
		// The sub-chunk after the edge starts a second late, on the same orbit.
		const probe = data.chunk(zone, 0)!.probes.find((p) => p.id === PROBE)!;
		const i = probe.subStartEt.findIndex((s) => Math.abs(s - holeEt) < 1);
		probe.subStartEt[i] += 1;
		(probe.subChunks[i] as KeplerDriftElts).tAnchorOffsetS = -1;
	}
	return data;
}

describe('a closed orbit across a short hole', () => {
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

	it.each(['seam', 'uncoverable'] as const)(
		'%s: one revolution',
		{ timeout: 300_000 },
		async (hole) => {
			const jd = utc(HEAD);
			const world = await openTrailWorld(orbitData(hole), FIXED, camera, jd, {
				activeSystemId: 'naif-4',
				focusedId: PROBE
			});
			await world.settledFrame(jd);
			await world.settledFrame(jd);
			const trail = readProbeTrail(world, PROBE)!;
			const truth = truthInFrame(world, PROBE, trail.frameKey);
			const rev = revolutionDays(
				truth,
				jd,
				30,
				trail.verts.map((v) => v.jd)
			);
			const drawn = jd - trail.verts[trail.verts.length - 1].jd;
			const i5 = worst(checkCoverage(trail, truth, rev.days));
			process.stdout.write(
				`[hole-orbit ${hole}] ${trail.verts.length} vertices, ${trail.breaks.length} gaps, ${drawn.toFixed(3)} d, ` +
					`${turns(trail).toFixed(3)} turns; oracle ${rev.closed ? rev.days.toFixed(3) + ' d' : 'open'}; I5 ${say(i5)}\n`
			);
			expect.soft(trail.frameKey).toBe('naif-499');
			expect.soft(rev.closed, 'the oracle closes the turn').toBe(true);
			expect.soft(turns(trail), 'turns drawn').toBeGreaterThan(0.97);
			expect.soft(turns(trail), 'turns drawn').toBeLessThan(1.03);
			expect.soft(Math.abs(drawn - rev.days), 'drawn days vs the oracle').toBeLessThan(0.01);
			expect.soft(say(i5), 'I5 over the revolution').toBe('ok');
		}
	);
});
