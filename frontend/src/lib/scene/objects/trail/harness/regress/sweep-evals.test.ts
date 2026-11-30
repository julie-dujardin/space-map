/**
 * A Chebyshev sub-chunk's sweep table steps through each segment as far as
 * the segment's arc-length bound allows at the distance where the step
 * starts, and reads the segment's ends off its coefficients. A segment that
 * turns a large arc (where the coefficients bound no least distance from the
 * centre) takes the steps its arc needs, not the cap, so the sweep of the
 * sub-chunks a window walks stays within a fresh window's budget.
 *
 * Invariant I7: at most 4096 position evaluations for a fresh window. The
 * Hayabusa, Magellan and Vikram sub-chunks need the data.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	evals as synthEvals,
	tdbJdToEt,
	type Conic
} from '../synthetic';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import type { Camera, ChunkSource, FixedBody, TrailWorld } from '../world';
import {
	DIR,
	FAR,
	counting,
	evals,
	fixedBodies,
	init,
	jdAtEt,
	readChunk,
	sourceFor,
	zoneSystem
} from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';

/** Evaluations and ms of the first `window()` that draws, over `count`. */
async function firstWindow(
	world: TrailWorld,
	id: string,
	jd: number,
	count: { n: number }
): Promise<{ evals: number; ms: number }> {
	const pt = world.bodyObjects.get(id)!.body.probeTrail!;
	const inner = pt.window.bind(pt);
	let first = -1;
	let ms = 0;
	pt.window = (req) => {
		const e = count.n;
		const a = performance.now();
		const w = inner(req);
		if (first < 0 && w) [first, ms] = [count.n - e, performance.now() - a];
		return w;
	};
	await world.settledFrame(jd);
	pt.window = inner;
	return { evals: first, ms };
}

describe('a Mars orbiter whose fit segments each turn half an orbit', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});

	it('sweeps within a fresh window', { timeout: 300_000 }, async () => {
		const mu = GM.get(499)!;
		const P = 2 * 3600;
		const a = Math.cbrt(mu * (P / (2 * Math.PI)) ** 2);
		const conic: Conic = {
			qKm: a,
			e: 0,
			iDeg: 40,
			omDeg: 20,
			wDeg: 80,
			tPeriEt: tdbJdToEt(START),
			mu
		};
		// One-hour segments on one-day sub-chunks.
		const data = buildChunks(
			[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
			[
				{
					zone: ZONES.mars.name,
					id: PROBE,
					fromJd: START,
					toJd: START + 60,
					sub: (s, e) => chebyshevSub((et) => conicKm(conic, et), s, e, 24, false)
				}
			]
		);
		const base = scenarios().find((x) => x.name === 'ellipse')!;
		const camera: Camera = {
			...base.camera,
			eye: base.camera.eye.map((x) => (x * a) / 3790) as [number, number, number]
		};
		const jd = utc(START + 20.03);
		const world = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
		const got = await firstWindow(world, PROBE, jd, synthEvals);
		const trail = readProbeTrail(world, PROBE)!;
		process.stdout.write(
			`[sweep-evals synthetic] ${trail.verts.length} vertices over ${((trail.jd - trail.verts[trail.verts.length - 1].jd) * 24).toFixed(2)} h; first window() ${got.evals} evaluations, ${got.ms.toFixed(1)} ms\n`
		);
		expect(trail.verts.length, 'vertices drawn').toBeGreaterThan(2);
		expect(got.evals, 'I7: evaluations of a fresh window').toBeLessThanOrEqual(4096);
	});
});

const CASES: [string, string, string, number, number][] = [
	['Hayabusa', 'probe-90976256', 'probes/small-bodies', 729, 0],
	['Magellan', 'probe-66510848', 'probes/venus', 87, 177],
	['Vikram (Chandrayaan-2)', 'probe-111718400', 'probes/earth-moon', 848, 7]
];

describe.skipIf(!DIR)('real data: sub-chunks whose segments turn large arcs', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c[1])));
		fixed = fixedBodies();
	}, 300_000);

	it.each(CASES)('%s', { timeout: 300_000 }, async (label, id, zone, idx, sub) => {
		const probe = readChunk(zone, idx)!.probes.find((p) => p.id === id)!;
		const jd = jdAtEt((probe.subStartEt[sub] + probe.subEndEt[sub]) / 2);
		const src: ChunkSource = counting(sourceFor(new Set([id])));
		const world = await openTrailWorld(src, fixed, FAR, jd, {
			activeSystemId: zoneSystem(zone),
			focusedId: id
		});
		const got = await firstWindow(world, id, jd, evals);
		const trail = readProbeTrail(world, id)!;
		process.stdout.write(
			`[sweep-evals ${label}] ${zone}/${idx} sub ${sub}, frame ${trail.frameKey}: ${trail.verts.length} vertices; first window() ${got.evals} evaluations, ${got.ms.toFixed(1)} ms\n`
		);
		expect(trail.verts.length, 'vertices drawn').toBeGreaterThan(2);
		expect(got.evals, 'I7: evaluations of a fresh window').toBeLessThanOrEqual(4096);
	});
});
