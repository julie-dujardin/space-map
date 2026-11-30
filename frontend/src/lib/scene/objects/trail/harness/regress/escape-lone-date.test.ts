/**
 * One date of the escape grid never starts an escape trail, however few
 * dates answer: while less than half of the share's weight answers, the rest
 * counts as bound, so a seam in the data or an Earth-flyby perigee cannot cut
 * the trail as a partly escaping one for the ~318 days the date stays in the
 * grid.
 *
 * The data: a synthetic bound orbit about the Sun (q = 1 AU, e = 0.2) whose
 * data starts between the grid's third and fourth newest dates, so two and a
 * half dates' weight answers, the second newest in a sub-chunk with a seam: a
 * fit 100 km/s off the path's speed, unbound there.
 *
 * Invariant: the trail is a bound one: not cut by length, no escape fade.
 */

import { describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';
import type { ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import { FIXED, GM, START, kmScene, utc } from '../scenarios';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	etToTdbJd,
	tdbJdToEt,
	type Conic,
	type Vec3,
	type ZoneSpec
} from '../synthetic';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const ZONE: ZoneSpec = {
	name: 'probes/interplanetary',
	fitCenterNaif: 10,
	startJd: START - 364 * 8,
	chunkDays: 364,
	subDays: 7,
	chunks: 10,
	float64: true
};
const CAMERA: Camera = {
	around: 'naif-10',
	eye: kmScene([0, 0, 6 * AU_KM]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};
const SUB_S = ZONE.subDays * SECONDS_PER_DAY;
/** The escape grid's step: an eighth of a chunk. */
const GRID_S = (ZONE.chunkDays * SECONDS_PER_DAY) / 8;
/** Half way between two grid dates: the newest date's weight is a half. */
const T_END = (Math.round(tdbJdToEt(START + 300) / GRID_S) + 1) * GRID_S;
const JD = utc(etToTdbJd(T_END));
const ZONE_ET = tdbJdToEt(ZONE.startJd);
const onGrid = (et: number) => ZONE_ET + Math.floor((et - ZONE_ET) / SUB_S) * SUB_S;
/** Grid date `j` back from the newest. */
const gridDate = (j: number) => T_END - (j + 0.5) * GRID_S;
/** Between the third and fourth newest dates. */
const DATA_FROM = onGrid(gridDate(2) - 0.4 * GRID_S);
const SEAM_FROM = onGrid(gridDate(1));
const SEAM_KMS = 100;

const conic: Conic = {
	qKm: AU_KM,
	e: 0.2,
	iDeg: 5,
	omDeg: 40,
	wDeg: 300,
	tPeriEt: tdbJdToEt(START + 100),
	mu: GM.get(10)!
};

/** The path, and in the seam's sub-chunk a fit that runs off it at
 *  {@link SEAM_KMS} along the Sun line. */
function fit(s: number, e: number) {
	const mid = (s + e) / 2;
	const seam = s === SEAM_FROM;
	return (et: number): Vec3 => {
		const p = conicKm(conic, et);
		if (!seam) return p;
		const r = Math.hypot(...p);
		const k = (SEAM_KMS * (et - mid)) / r;
		return [p[0] * (1 + k), p[1] * (1 + k), p[2] * (1 + k)];
	};
}

const data = buildChunks(
	[ZONE],
	[
		{
			zone: ZONE.name,
			id: PROBE,
			fromJd: etToTdbJd(DATA_FROM),
			toJd: START + 364,
			sub: (s, e) => chebyshevSub(fit(s, e), s, e, 16, false)
		}
	]
);

describe('one unbound date among few that answer', () => {
	it('starts no escape trail', { timeout: 600_000 }, async () => {
		for (const [k, v] of GM) gm.set(k, v);
		const world = await openTrailWorld(data, FIXED, CAMERA, JD, { focusedId: PROBE });
		await world.settledFrame(JD);
		await world.settledFrame(JD);
		const t = readProbeTrail(world, PROBE)!;
		const st = world.bodyObjects.get(PROBE)!.trail!.userData.probeLine as ProbeLineState;
		const built = (
			world.bodies.get(PROBE)!.probeTrail as unknown as { built: { escapes: boolean } }
		).built;
		const span = JD - t.verts[t.verts.length - 1].jd;
		process.stdout.write(
			`[escape-lone-date] frame ${t.frameKey}; data from ${((T_END - DATA_FROM) / SECONDS_PER_DAY).toFixed(1)} d back, seam ${((T_END - SEAM_FROM) / SECONDS_PER_DAY).toFixed(1)} d back; drawn ${span.toFixed(1)} d, cut by length ${built.escapes}, fade ${st.window?.fullReach}\n`
		);
		expect(t.frameKey).toBe('naif-10');
		expect.soft(built.escapes, 'cut as an escape trail').toBe(false);
		expect(st.window?.fullReach, 'escape fade').toBe(0);
	});
});
