/**
 * A camera follows the probe close up while the clock plays, so each frame
 * refines the trail near a new place. The sample memo carries only what the
 * last window read, so the samples a trail keeps stay bounded by one window.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { truthInFrame } from '../oracle';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	evals,
	tdbJdToEt,
	type Conic,
	type Vec3
} from '../synthetic';
import { AU_KM } from '#lib/math/units.ts';
import { kmToScene } from '#lib/math/units.ts';
import { MAX_TRAIL_SAMPLES } from '#lib/fetch/position/probes/trail.ts';
import type { Camera, TrailWorld } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const SEC = 1 / 86400;

interface Kept {
	points: number;
	errors: number;
}

/** Samples and chord errors the trail of `id` keeps between frames. */
function kept(world: TrailWorld, id: string): Kept {
	const trail = world.bodyObjects.get(id)!.body.probeTrail as unknown as {
		memo: Record<
			'cur' | 'prev',
			Map<unknown, Map<string, { pts: Map<number, unknown>; devs: Map<number, number> }>>
		>;
	};
	const seen = new Set<unknown>();
	const out = { points: 0, errors: 0 };
	for (const side of [trail.memo.cur, trail.memo.prev]) {
		for (const subs of side.values()) {
			for (const sub of subs.values()) {
				if (seen.has(sub)) continue;
				seen.add(sub);
				out.points += sub.pts.size;
				out.errors += sub.devs.size;
			}
		}
	}
	return out;
}

describe.each([
	['ellipse', 50, 10, 6000],
	['float32-cheb', 500, 10, 6000]
] as const)('%s, camera %i km behind the probe, %i s per frame', (name, camKm, stepS, frames) => {
	it('keeps a bounded number of samples', { timeout: 300_000 }, async () => {
		const s = scenarios().find((x) => x.name === name)!;
		const jd0 = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd0, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		await world.frame(jd0);
		const truth = truthInFrame(world, s.probeId, s.frameKey);
		let peak: Kept = { points: 0, errors: 0 };
		let drawnPeak = 0;
		let evalsSum = 0;
		let ms = 0;
		const log: string[] = [];
		for (let k = 1; k <= frames; k++) {
			const jd = jd0 + k * stepS * SEC;
			const head = truth(jd)!;
			const out = 1 + kmToScene(camKm) / Math.hypot(...head);
			world.camera = {
				...s.camera,
				around: s.frameKey,
				eye: head.map((x) => x * out) as Vec3,
				target: head
			};
			evals.n = 0;
			const t0 = performance.now();
			await world.frame(jd);
			ms += performance.now() - t0;
			evalsSum += evals.n;
			const now = kept(world, s.probeId);
			if (now.points > peak.points) peak = now;
			drawnPeak = Math.max(drawnPeak, readProbeTrail(world, s.probeId)!.verts.length);
			if (k % 1000 === 0) log.push(`${k}: ${now.points}`);
		}
		const mb = (peak.points * 120 + peak.errors * 40) / 2 ** 20;
		process.stdout.write(
			`[memo ${name}] ${frames} frames (${((frames * stepS) / 3600).toFixed(1)} h of flight): ` +
				`kept samples peak ${peak.points} (+${peak.errors} errors, ~${mb.toFixed(0)} MB), ` +
				`drawn vertices peak ${drawnPeak}, evals/frame ${(evalsSum / frames).toFixed(0)}, ` +
				`frame ${(ms / frames).toFixed(2)} ms; kept by frame: ${log.join(', ')}\n`
		);
		expect
			.soft(peak.points, 'samples kept by one trail')
			.toBeLessThanOrEqual(4 * MAX_TRAIL_SAMPLES);
		expect.soft(peak.points, 'samples kept vs vertices drawn').toBeLessThanOrEqual(8 * drawnPeak);
	});
});

describe('heliocentric cruise (624 d period), camera 50 km from the probe, 1 d/s', () => {
	it('keeps a bounded number of samples', { timeout: 300_000 }, async () => {
		const zone = {
			name: 'probes/interplanetary',
			fitCenterNaif: 10,
			startJd: START - 364 * 4,
			chunkDays: 364,
			subDays: 7,
			chunks: 8,
			float64: true
		};
		const c: Conic = {
			qKm: AU_KM,
			e: 0.3,
			iDeg: 5,
			omDeg: 40,
			wDeg: 30,
			tPeriEt: tdbJdToEt(START - 500),
			mu: GM.get(10)!
		};
		const id = 'probe-1001';
		const data = buildChunks(
			[zone],
			[
				{
					zone: zone.name,
					id,
					fromJd: zone.startJd,
					toJd: zone.startJd + 364 * 8,
					sub: (s0, e0) => chebyshevSub((et) => conicKm(c, et), s0, e0, 4, false)
				}
			]
		);
		const base: Camera = {
			around: 'naif-10',
			eye: [0, 1, 0],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const jd0 = utc(START + 20);
		const world = await openTrailWorld(data, FIXED, base, jd0, { focusedId: id });
		await world.frame(jd0);
		const truth = truthInFrame(world, id, 'naif-10');
		const frames = 18000;
		const log: string[] = [];
		let peak: Kept = { points: 0, errors: 0 };
		let drawnPeak = 0;
		let evalsSum = 0;
		let ms = 0;
		for (let k = 1; k <= frames; k++) {
			const jd = jd0 + k / 60;
			const head = truth(jd)!;
			const out = 1 + kmToScene(50) / Math.hypot(...head);
			world.camera = { ...base, eye: head.map((x) => x * out) as Vec3, target: head };
			evals.n = 0;
			const t0 = performance.now();
			await world.frame(jd);
			ms += performance.now() - t0;
			evalsSum += evals.n;
			const now = kept(world, id);
			if (now.points > peak.points) peak = now;
			drawnPeak = Math.max(drawnPeak, readProbeTrail(world, id)?.verts.length ?? 0);
			if (k % 3000 === 0) log.push(`${k}: ${now.points}`);
		}
		const mb = (peak.points * 120 + peak.errors * 40) / 2 ** 20;
		process.stdout.write(
			`[memo cruise] ${frames} frames (${frames / 60} d of flight, 5 min of play): ` +
				`kept samples peak ${peak.points} (+${peak.errors} errors, ~${mb.toFixed(0)} MB), ` +
				`drawn vertices peak ${drawnPeak}, evals/frame ${(evalsSum / frames).toFixed(0)}, ` +
				`frame ${(ms / frames).toFixed(2)} ms; kept by frame: ${log.join(', ')}\n`
		);
		expect
			.soft(peak.points, 'samples kept by one trail')
			.toBeLessThanOrEqual(4 * MAX_TRAIL_SAMPLES);
		expect.soft(peak.points, 'samples kept vs vertices drawn').toBeLessThanOrEqual(8 * drawnPeak);
	});
});
