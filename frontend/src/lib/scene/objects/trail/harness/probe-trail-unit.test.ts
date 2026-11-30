/**
 * Layer 1 of the probe trail harness (PLAN.md §6): synthetic ephemerides
 * through the adapter, checked against the invariants of §5 for a fixed
 * camera. Each scenario stresses one part of the trail code.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, scenarios, type Scenario } from './scenarios';
import {
	detachTrail,
	openTrailWorld,
	probeTrailVertices,
	readProbeTrail
} from './probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCoverage,
	checkCrossings,
	checkHead,
	checkOnPath,
	describe as say,
	polylineGapPx,
	projector,
	sameTrail,
	sceneToKm,
	spheresAround,
	trailLengthKm,
	truthInFrame,
	worst
} from './oracle';
import { evals } from './synthetic';
import { Report } from './report';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { ESCAPE_TRAIL_SUN_SHARE } from '#lib/fetch/position/probes/trail.ts';
import type { Camera } from './world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const ALL = scenarios();
const invariants = new Report('layer1-invariants', [
	'scenario',
	'jd',
	'frame',
	'n',
	'I1',
	'I2',
	'I3',
	'I4',
	'I5'
]);
const history = new Report('layer1-i6', ['scenario', 'history', 'same', 'n fresh/hist', 'gap px']);
const escapeReport = new Report('layer1-escape', [
	'jd',
	'model verts',
	'length AU',
	'model worst km'
]);
const budget = new Report('layer1-i7', [
	'scenario',
	'fresh',
	'1x/frame',
	'1d/s/frame',
	'1y/s/frame'
]);
afterAll(() => {
	invariants.flush();
	history.flush();
	budget.flush();
	escapeReport.flush();
});

/** Fresh-load trail of `s` at `jd`, with the play of its own history. */
async function trailAt(s: Scenario, jd: number, frames?: number[]) {
	return probeTrailVertices(
		s.data,
		FIXED,
		s.probeId,
		s.activeSystemId,
		jd,
		s.camera,
		frames ?? s.history?.(jd),
		undefined,
		s.rides
	);
}

describe.each(ALL)('$name', (s) => {
	it.each(s.jds)('holds I1-I5 at jd %s', async (jd) => {
		const { trail, world } = await trailAt(s, jd);
		expect(trail).not.toBeNull();
		if (!trail) return;
		const lag = s.lagrange ? jd : undefined;
		const truth = truthInFrame(world, s.probeId, s.frameKey, lag, s.truthRide);
		const proj = projector(s.camera, cameraOffset(world, s.frameKey));
		const i1 = worst(checkOnPath(trail, truth, proj));
		const i2 = worst(checkChords(trail, truth, proj));
		const i3 = worst(checkCrossings(trail, truth, spheresAround(world, trail.frameKey)));
		const i4 = worst(checkHead(trail, truth, proj));
		const i5 = s.spanDays > 0 ? worst(checkCoverage(trail, truth, s.spanDays)) : null;
		invariants.add([
			s.name,
			jd.toFixed(4),
			trail.frameKey,
			trail.verts.length,
			say(i1),
			say(i2),
			say(i3),
			say(i4),
			say(i5)
		]);
		expect.soft(trail.frameKey, 'frame').toBe(s.frameKey);
		expect.soft(say(i1), 'I1 on path').toBe('ok');
		expect.soft(say(i2), 'I2 chord vs dense truth').toBe('ok');
		expect.soft(say(i3), 'I3 no phantom crossing').toBe('ok');
		expect.soft(say(i4), 'I4 head').toBe('ok');
		expect.soft(say(i5), 'I5 coverage').toBe('ok');
	});

	it.runIf(!s.history)('draws the same trail however the clock got there (I6)', async () => {
		const jd = s.jds[0];
		const { trail: fresh, world } = await trailAt(s, jd);
		if (!fresh) throw new Error('no trail');
		const proj = projector(s.camera, cameraOffset(world, s.frameKey));
		const minute = 1 / 1440;
		// A carried craft is in the scene over its ride only.
		const from = s.rides?.[0].carriedFrom.start_jd ?? -Infinity;
		const inScene = (ts: number[]) => ts.filter((t) => t > from + minute);
		const plays: [string, number[]][] = [
			['1 h/s forward', Array.from({ length: 120 }, (_, k) => jd - (120 - k) * minute)],
			['1 h/s reverse', Array.from({ length: 120 }, (_, k) => jd + (120 - k) * minute)],
			['jump from -3 d', [Math.max(jd - 3, from + minute)]],
			['1 d/s forward', inScene(Array.from({ length: 60 }, (_, k) => jd - (60 - k) / 60))]
		];
		let allSame = true;
		for (const [label, frames] of plays) {
			const { trail } = await trailAt(s, jd, frames);
			if (!trail) throw new Error('no trail');
			const same = sameTrail(fresh, trail);
			allSame &&= same;
			history.add([
				s.name,
				label,
				same ? 'yes' : 'NO',
				`${fresh.verts.length}/${trail.verts.length}`,
				polylineGapPx(fresh, trail, proj).toFixed(2)
			]);
		}
		expect(allSame, 'I6 path independence').toBe(true);
	});

	it.runIf(!s.history)('stays within the evaluation budget (I7)', async () => {
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId,
			rides: s.rides
		});
		evals.n = 0;
		await world.frame(jd);
		const fresh = evals.n;
		const perFrame = async (dtDays: number, frames: number): Promise<number> => {
			evals.n = 0;
			let t = world.jd;
			for (let k = 0; k < frames; k++) await world.frame((t += dtDays));
			return Math.round(evals.n / frames);
		};
		const oneX = await perFrame(1 / 86400 / 60, 60);
		const day = await perFrame(1 / 60, 30);
		const year = await perFrame(365.25 / 60, 3);
		budget.add([s.name, fresh, oneX, day, year]);
		expect.soft(fresh, 'fresh window evals').toBeLessThanOrEqual(4096);
		expect.soft(oneX, '1x evals per frame').toBeLessThanOrEqual(64);
		expect.soft(day, '1 d/s evals per frame').toBeLessThanOrEqual(4096);
	});
});

describe('escape trail', () => {
	it('reaches its length share past the held data, on the solar conic', async () => {
		const s = ALL.find((x) => x.name === 'escape')!;
		for (const jd of s.jds) {
			const { trail, world } = await trailAt(s, jd);
			if (!trail) throw new Error('no trail');
			const model = trail.verts.filter((v) => v.model);
			const head = Math.hypot(...trail.verts[0].pos);
			const lenKm = trailLengthKm(trail);
			const truth = truthInFrame(world, s.probeId, s.frameKey);
			let worstKm = 0;
			for (const v of model) {
				const t = truth(v.jd);
				if (t) worstKm = Math.max(worstKm, sceneToKm(Math.hypot(...v.pos.map((x, k) => x - t[k]))));
			}
			escapeReport.add([
				jd.toFixed(2),
				model.length,
				(lenKm / AU_KM).toFixed(2),
				worstKm.toFixed(1)
			]);
			expect(model.length, 'model vertices').toBeGreaterThan(0);
			expect(lenKm / sceneToKm(head), 'length share').toBeGreaterThanOrEqual(
				ESCAPE_TRAIL_SUN_SHARE
			);
		}
	});
});

describe('paused clock', () => {
	it('refines the trail when the camera comes close (I6)', async () => {
		const s = ALL.find((x) => x.name === 'ellipse')!;
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		await world.frame(jd);
		const far = readProbeTrail(world, s.probeId)!;
		// 100 km out from a vertex half way along the trail.
		const v = far.verts[Math.floor(far.verts.length / 2)].pos;
		const r = Math.hypot(...v);
		const out = 1 + kmToScene(100) / r;
		const near: Camera = { ...s.camera, eye: [v[0] * out, v[1] * out, v[2] * out], target: v };
		world.camera = near;
		world.pausedFrame();
		const paused = readProbeTrail(world, s.probeId)!;
		const fresh = await openTrailWorld(s.data, FIXED, near, jd, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		await fresh.frame(jd);
		const ref = readProbeTrail(fresh, s.probeId)!;
		expect(paused.verts.length, 'refined').toBeGreaterThan(far.verts.length);
		expect(sameTrail(paused, ref), 'same as a fresh load at that camera').toBe(true);
	});
});

describe('hidden trails (I8)', () => {
	it.each(ALL.filter((s) => !s.history))('$name does no trail work while hidden', async (s) => {
		const jd = s.jds[0];
		const open = () =>
			openTrailWorld(s.data, FIXED, s.camera, jd, {
				visible: false,
				activeSystemId: s.activeSystemId,
				focusedId: s.probeId,
				rides: s.rides
			});
		const hidden = await open();
		const bare = await open();
		detachTrail(bare, s.probeId);
		const dates = [jd, jd + 0.01, jd + 0.02, jd + 0.5, jd - 1, jd - 0.99];
		let extra = 0;
		for (const t of dates) {
			evals.n = 0;
			await hidden.frame(t);
			const a = evals.n;
			evals.n = 0;
			await bare.frame(t);
			extra += a - evals.n;
		}
		expect(readProbeTrail(hidden, s.probeId)).not.toBeNull();
		expect(extra, 'evals spent on a hidden trail').toBe(0);
	});
});
