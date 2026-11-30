/**
 * A revolution is not summed across a hole in the data into a leg that is
 * open. Two flybys of one body inside one chunk of its zone each sweep well
 * over half a turn; summed across the hole between them they would make a
 * turn, and the trail would end inside the older leg. Neither sweeps a turn
 * by itself, and how much of an open leg past a hole a revolution holds is
 * unknown, so the trail ends at the hole: the newer flyby whole, nothing of
 * the older. Every hole the trail draws as a gap counts: no record, an
 * uncoverable sub-chunk, and a Kepler fit with no mean motion (no GM for the
 * frame body, or a drift fit that does not move).
 *
 * Invariant I5 over the span the oracle reads (`revolutionDays`, the same
 * rule on the dense truth), and nothing drawn older than the hole.
 * BepiColombo's fifth and sixth Mercury flybys need the data.
 */

import { beforeAll, describe, expect, it, onTestFinished, vi } from 'vitest';
import { jdToEt } from '#lib/time/jd.ts';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import {
	checkCoverage,
	describe as say,
	revolutionDays,
	truthInFrame,
	turns,
	worst,
	type Truth
} from '../oracle';
import { PROBE_METHOD_KEPLER_DRIFT, PROBE_METHOD_KEPLER_PURE } from '#lib/fetch/position/format.ts';
import type { SubChunk } from '#lib/fetch/position/probes/parse.ts';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	conicKm,
	tdbJdToEt,
	type Conic,
	type RecordSpec
} from '../synthetic';
import type { Camera, FixedBody, TrailWorld } from '../world';
import { DIR, fixedBodies, init, openFor } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';

/** The oldest drawn date, and whether the data has the craft just before it. */
function oldestEnd(trail: ProbeTrail, truth: Truth): { jd: number; older: boolean } {
	const jd = trail.verts[trail.verts.length - 1].jd;
	return { jd, older: truth(jd - 0.02) !== null };
}

describe('two Mars flybys a stretch with no data apart', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});
	const flyby = (tpDays: number): Conic => ({
		qKm: 5000,
		e: 1.3,
		iDeg: 25,
		omDeg: 70,
		wDeg: 10,
		tPeriEt: tdbJdToEt(START + tpDays),
		mu: GM.get(499)!
	});
	const first = flyby(5.5);
	const second = flyby(15.5);
	const cheb = (c: Conic) => (s: number, e: number) =>
		chebyshevSub((et) => conicKm(c, et), s, e, 8, false);
	const camera: Camera = {
		around: 'naif-499',
		eye: kmScene([0, -60000, 180000]),
		target: [0, 0, 0],
		fovDeg: 50,
		heightPx: 1080
	};
	const zone = ZONES.mars.name;
	const still = { aKm: 20000, e: 0.2, iRad: 0.3, om0: 0.1, w0: 0.2, m0: 1, tAnchorOffsetS: 0 };
	const pure: SubChunk = { method: PROBE_METHOD_KEPLER_PURE, ...still };
	const drift: SubChunk = {
		method: PROBE_METHOD_KEPLER_DRIFT,
		...still,
		omDot: 0,
		wDot: 0,
		nMeanRadS: 0
	};
	/** The flybys, and `between` over the days from one to the other. */
	const around = (between: SubChunk): RecordSpec[] => [
		{
			zone,
			id: PROBE,
			fromJd: START + 4,
			toJd: START + 17,
			sub: (s, e) =>
				s < tdbJdToEt(START + 7) - 1
					? cheb(first)(s, e)
					: s < tdbJdToEt(START + 14) - 1
						? between
						: cheb(second)(s, e)
		}
	];
	/** [name, records, the frame body has a GM] */
	const cases: [string, RecordSpec[], boolean][] = [
		[
			'no record between',
			[
				{ zone, id: PROBE, fromJd: START + 4, toJd: START + 7, sub: cheb(first) },
				{ zone, id: PROBE, fromJd: START + 14, toJd: START + 17, sub: cheb(second) }
			],
			true
		],
		['uncoverable sub-chunks between', around(UNCOVERABLE), true],
		['Kepler-pure sub-chunks with no GM between', around(pure), false],
		['Kepler-drift sub-chunks with no mean motion between', around(drift), true]
	];

	it.each(cases)(
		'%s: the trail ends at the hole',
		{ timeout: 300_000 },
		async (_, records, hasGm) => {
			if (!hasGm) gm.delete(499);
			onTestFinished(() => void gm.set(499, GM.get(499)!));
			const data = buildChunks([ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars], records);
			for (const day of [15.8, 16.3]) {
				const jd = utc(START + day);
				const world: TrailWorld = await openTrailWorld(data, FIXED, camera, jd, {
					activeSystemId: 'naif-4',
					focusedId: PROBE
				});
				await world.settledFrame(jd);
				await world.settledFrame(jd);
				const trail = readProbeTrail(world, PROBE)!;
				const truth = truthInFrame(world, PROBE, trail.frameKey);
				const end = oldestEnd(trail, truth);
				const rev = revolutionDays(truth, jd, 30);
				const i5 = worst(checkCoverage(trail, truth, rev.days));
				process.stdout.write(
					`[flyby-gap ${_}] day ${day}: ${trail.verts.length} vertices, ${trail.breaks.length} gaps, ${turns(trail).toFixed(2)} turns, ` +
						`oldest day ${(end.jd - utc(START)).toFixed(3)} (data just older: ${end.older}); oracle ${rev.days.toFixed(3)} d, I5 ${say(i5)}\n`
				);
				expect.soft(trail.frameKey).toBe('naif-499');
				expect.soft(end.older, `day ${day}: the trail ends where its data does`).toBe(false);
				expect
					.soft(end.jd, `day ${day}: nothing older than the hole`)
					.toBeGreaterThanOrEqual(utc(START + 14) - 1e-6);
				expect.soft(say(i5), `day ${day}: I5 over the oracle's span`).toBe('ok');
			}
		}
	);
});

const MPO = 'probe-110526464';

describe.skipIf(!DIR)('real data: BepiColombo at its sixth Mercury flyby', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([MPO]));
		fixed = fixedBodies();
	}, 120_000);

	it.each([2460683.9, 2460684.3])('draws the last flyby whole (%f)', async (jd) => {
		const { world, trail: first } = await openFor(fixed, MPO, jd, 'naif-1');
		if (!first || first.verts.length < 2) throw new Error('no trail');
		const r = Math.hypot(...first.body!);
		world.camera = {
			around: first.frameKey,
			eye: [0, r * 1.5, r * 4],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		world.pausedFrame();
		const trail = readProbeTrail(world, MPO)!;
		const truth = truthInFrame(world, MPO, trail.frameKey);
		const chunk = world.store.probeInFrame(MPO, jdToEt(jd), trail.frameKey)!.record.chunkS / 86400;
		const end = oldestEnd(trail, truth);
		const rev = revolutionDays(truth, jd, chunk);
		const i5 = worst(checkCoverage(trail, truth, rev.days));
		process.stdout.write(
			`[flyby-gap BepiColombo] ${jd}: ${trail.verts.length} vertices, ${trail.breaks.length} gaps, ${turns(trail).toFixed(2)} turns, ` +
				`oldest ${end.jd.toFixed(4)} (data just older: ${end.older}); oracle ${rev.days.toFixed(3)} of ${chunk} d, I5 ${say(i5)}\n`
		);
		expect.soft(trail.frameKey).toBe('naif-199');
		expect.soft(end.older, 'the trail ends where its data does').toBe(false);
		expect.soft(trail.breaks.length, 'one run: the last flyby').toBe(0);
		expect.soft(say(i5), "I5 over the oracle's span").toBe('ok');
	});
});
