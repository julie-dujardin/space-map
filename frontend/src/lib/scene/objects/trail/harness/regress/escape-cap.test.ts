/**
 * A partly escaping trail is cut at (1 − s)·D + s·(far − head segment), D
 * the length of all its data. Where sampling that data spends the sample
 * budget, D is not known: the window coarsens, as a window over the budget
 * does, rather than cut from the length of the samples it had room for,
 * which depends on the tolerance and the camera. So the cut follows the
 * length of all the data, at the tolerance the window is drawn at.
 *
 * The data: a synthetic hyperbolic escape about the Sun, 23 AU out, whose
 * data starts some 100 d before the clock (so of the escape grid's dates
 * only the newest, at three quarters of its weight, and the next answer:
 * under half the grid's weight, the rest counted as bound, a share s of
 * 1/2), and whose oldest 42 d bob 8 million km in and out every 30 minutes:
 * over the budget at the finest tolerance, in it at a coarser one. Its twin
 * is the same data with a Sun GM that binds the craft, a bound trail drawn
 * whole: its length is D.
 *
 * Invariant: the escape trail is drawn at its twin's tolerance, and its
 * length is (1 − s)·D + s·(far − head segment) past the head segment, to the
 * step its cut moves in.
 */

import { describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { ESCAPE_TRAIL_SUN_SHARE } from '#lib/fetch/position/probes/trail.ts';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';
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
import { openTrailWorld, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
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
	eye: kmScene([0, 0, 120 * AU_KM]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};
const SUB_S = ZONE.subDays * SECONDS_PER_DAY;
/** The escape grid's step: an eighth of a chunk. */
const GRID_S = (ZONE.chunkDays * SECONDS_PER_DAY) / 8;
/** Three quarters of the way between two grid dates near START + 300: the
 *  newest date's weight is three quarters. */
const T_END = (Math.round(tdbJdToEt(START + 300) / GRID_S) + 0.25) * GRID_S;
const JD = utc(etToTdbJd(T_END));
const ZONE_ET = tdbJdToEt(ZONE.startJd);
const onGrid = (et: number) => ZONE_ET + Math.floor((et - ZONE_ET) / SUB_S) * SUB_S;
/** Between the second and third newest grid dates. */
const DATA_FROM = onGrid(T_END - 2.2 * GRID_S);
const BOB_TO = DATA_FROM + 6 * SUB_S;
const BOB_KM = 8e6;
const BOB_PERIOD_S = 1800;

const conic: Conic = {
	qKm: 0.2 * AU_KM,
	e: 3,
	iDeg: 20,
	omDeg: 40,
	wDeg: 300,
	tPeriEt: tdbJdToEt(START - 100),
	mu: GM.get(10)!
};

function path(et: number): Vec3 {
	const p = conicKm(conic, et);
	if (et >= BOB_TO) return p;
	const r = Math.hypot(...p);
	const k = 1 + (BOB_KM * Math.sin((2 * Math.PI * (et - DATA_FROM)) / BOB_PERIOD_S)) / r;
	return [p[0] * k, p[1] * k, p[2] * k];
}

const data = buildChunks(
	[ZONE],
	[
		{
			zone: ZONE.name,
			id: PROBE,
			fromJd: etToTdbJd(DATA_FROM),
			toJd: START + 364,
			sub: (s, e) => chebyshevSub(path, s, e, s < BOB_TO ? 1200 : 16, false)
		}
	]
);

const len = (a: readonly number[], b: readonly number[]) =>
	Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

/** Length along every segment, gaps as their chords, scene units. */
function lengthOf(t: ProbeTrail): number {
	let d = 0;
	for (let i = 0; i + 1 < t.verts.length; i++) d += len(t.verts[i].pos, t.verts[i + 1].pos);
	return d;
}

async function trailWith(sunGm: number): Promise<ProbeTrail> {
	for (const [k, v] of GM) gm.set(k, v);
	gm.set(10, sunGm);
	const world = await openTrailWorld(data, FIXED, CAMERA, JD, { focusedId: PROBE });
	await world.settledFrame(JD);
	await world.settledFrame(JD);
	return readProbeTrail(world, PROBE)!;
}

describe('a partly escaping trail over the sample budget', () => {
	it('is cut from the length of all its data', { timeout: 600_000 }, async () => {
		const esc = await trailWith(GM.get(10)!);
		// Bound at every date: μ/r above the bob's speed squared over two.
		const twin = await trailWith(1e20);
		const head = esc.verts[0].pos;
		const r = Math.hypot(...head);
		const hs = len(head, esc.verts[1].pos);
		const D = lengthOf(twin) - len(twin.verts[0].pos, twin.verts[1].pos);
		const s = 0.5;
		const far = ESCAPE_TRAIL_SUN_SHARE * r;
		const want = hs + (1 - s) * D + s * (far - hs);
		const got = lengthOf(esc);
		const au = kmScene([AU_KM, 0, 0])[0];
		process.stdout.write(
			`[escape-cap] head ${(r / au).toFixed(2)} AU; twin (bound): ${twin.verts.length} vertices, scale ${twin.scale}, D ${(D / au).toFixed(2)} AU; escape: ${esc.verts.length} vertices, scale ${esc.scale}, length ${(got / au).toFixed(3)} AU against ${(want / au).toFixed(3)} AU asked\n`
		);
		expect
			.soft(twin.scale, 'the twin is over the budget at the finest tolerance')
			.toBeGreaterThan(1);
		expect.soft(esc.scale, 'drawn at the twin’s tolerance').toBe(twin.scale);
		expect(Math.abs(got - want), 'the length asked').toBeLessThan(2 ** -10 * r);
	});
});
