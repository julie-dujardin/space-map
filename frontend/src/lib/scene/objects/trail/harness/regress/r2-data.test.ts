/**
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * perturbed, small-body and unsteady fits, whose two-body energy is noise.
 * Each trail spans the last revolution its positions sweep, so each draws
 * about one loop, on its path, at the camera's tolerance, and the span moves
 * with the date.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import {
	checkChords,
	checkCrossings,
	checkOnPath,
	describe as say,
	MAX_COARSE_TURNS,
	projector,
	truthInFrame,
	turns,
	worst,
	type Violation
} from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody, TrailWorld } from '../world';
import { DIR, fixedBodies, init, openFor, radii } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const DAWN = 'probe-101912576';
const OSIRIS = 'probe-107429888';
const CLEMENTINE = 'probe-73691136';
const HAYABUSA = 'probe-90976256';

const SLIM = 'probe-117895168';
const ROSETTA = 'probe-88698880';
const HAYABUSA2 = 'probe-112156672';

const note = (s: string) => process.stdout.write(`[r2-data] ${s}\n`);

/** The worst violation with a measured size, beside the oracle's worst. */
const measured = (vs: Violation[]): string =>
	say(worst(vs.filter((v) => Number.isFinite(v.px)))) + ` (${vs.length} segments)`;

describe.skipIf(!DIR)('real data: one revolution', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([DAWN, OSIRIS, CLEMENTINE, HAYABUSA, SLIM, ROSETTA, HAYABUSA2]));
		fixed = fixedBodies();
	}, 120_000);

	/** The trail of `id` at `jd`, built and read with one camera: looking at
	 *  the frame body from `km` away, or from four trail radii when not given. */
	const view = async (
		id: string,
		sys: string | null,
		jd: number,
		km?: number
	): Promise<{ world: TrailWorld; trail: ProbeTrail; camera: Camera; days: number }> => {
		const { world, trail: first } = await openFor(fixed, id, jd, sys);
		if (!first || first.verts.length < 2) throw new Error('no trail');
		const r = Math.max(Math.hypot(...first.body!), 1e-12);
		const d = km === undefined ? r : kmToScene(km) / 4.3;
		const camera: Camera = {
			around: first.frameKey,
			eye: [0, d * 1.5, d * 4],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		world.camera = camera;
		world.pausedFrame();
		const trail = readProbeTrail(world, id)!;
		const days = jd - trail.verts[trail.verts.length - 1].jd;
		return { world, trail, camera, days };
	};

	const report = (name: string, jd: number, t: ProbeTrail, days: number) =>
		note(
			`${name} ${jd}: frame ${t.frameKey}, ${days.toFixed(3)} d, ${turns(t).toFixed(1)} turns, ` +
				`${t.verts.length} vertices, ${t.breaks.length} gaps, scale ${t.scale}/${t.viewScale}`
		);

	/**
	 * Dawn leaves Vesta (escape 2012-09-05). Its head record is the
	 * interplanetary one stamped with Vesta as fit centre, where an open orbit
	 * spans one 364-d chunk: the escape leg closes one loop into the orbits it
	 * left, so it draws about a turn, on its path, not the year of orbits.
	 */
	it.each([2456186.6, 2456200.5, 2456214.4])(
		'Dawn leaving Vesta draws its escape leg, not a year of orbits (%f)',
		async (jd) => {
			const { world, trail, camera, days } = await view(DAWN, null, jd);
			report('Dawn', jd, trail, days);
			const truth = truthInFrame(world, DAWN, trail.frameKey);
			expect.soft(trail.frameKey).toBe('spkid-20000004');
			const chords = checkChords(trail, truth, projector(camera));
			note(`Dawn: I2 worst measured ${measured(chords)}`);
			expect.soft(say(worst(chords)), 'I2').toBe('ok');
			expect.soft(trail.viewScale, 'camera tolerance multiple').toBe(1);
			expect.soft(turns(trail), 'turns about Vesta').toBeLessThan(MAX_COARSE_TURNS);
			expect.soft(trail.verts.length, 'vertices (cap is 8192 samples + head)').toBeLessThan(8193);
		}
	);

	/**
	 * Dawn at Ceres after the mission, to this month. The head record is the
	 * interplanetary one (weekly fits, stamped Ceres), ranked above the daily
	 * small-bodies record, where a fit's energy reads open or a period of
	 * thousands of days. The positions sweep one orbit, so the trail draws one
	 * and holds no interplanetary chunk past the clock's window.
	 */
	it.each([
		['2019-04-08', 2458582.2],
		['2025-10-14', 2460962.7],
		['2026-11-08', 2461353.0],
		['2026-11-21', 2461366.2]
	])('Dawn at Ceres draws about one orbit (%s)', async (_d, jd) => {
		const { world, trail, camera, days } = await view(DAWN, null, jd);
		report('Dawn', jd, trail, days);
		const truth = truthInFrame(world, DAWN, trail.frameKey);
		const held = world.store.residentIndices('probes/interplanetary');
		note(`Dawn: interplanetary chunks resident ${held.join(',')}`);
		const chords = checkChords(trail, truth, projector(camera));
		note(`Dawn: I2 worst measured ${measured(chords)}`);
		const hit = checkCrossings(trail, truth, [
			{ id: trail.frameKey, center: [0, 0, 0], radiusKm: radii.get(2000001) ?? 469.7 }
		]);
		expect.soft(trail.frameKey).toBe('naif-2000001');
		expect.soft(say(worst(chords)), 'I2').toBe('ok');
		expect.soft(say(worst(hit)), 'I3 through Ceres').toBe('ok');
		expect.soft(turns(trail), 'turns about Ceres').toBeLessThan(MAX_COARSE_TURNS);
		expect.soft(held.length, 'interplanetary chunks resident (clock window is 3)').toBeLessThan(4);
	});

	/**
	 * OSIRIS-APEX at Apophis, the last days of its data. The head is inside a
	 * near-parabolic Kepler sub-chunk whose two-body period is 9,390 d; the
	 * positions sweep one orbit in days.
	 */
	it.each([2462746.6, 2462748.2])(
		'OSIRIS-APEX at Apophis spans one orbit in a near-parabolic Kepler sub-chunk (%f)',
		async (jd) => {
			const { world, trail, camera, days } = await view(OSIRIS, null, jd);
			report('OSIRIS-APEX', jd, trail, days);
			const truth = truthInFrame(world, OSIRIS, trail.frameKey);
			expect.soft(trail.frameKey).toBe('spkid-20099942');
			expect.soft(say(worst(checkChords(trail, truth, projector(camera)))), 'I2').toBe('ok');
			expect.soft(days, 'days drawn').toBeLessThan(40);
			expect.soft(turns(trail), 'turns about Apophis').toBeLessThan(MAX_COARSE_TURNS);
		}
	);

	/**
	 * A craft that leaves after an orbit phase, or whose fit's energy reads
	 * open: its trail closes one loop, so with the camera at the frame body
	 * the window fits the budget at the camera's own tolerance.
	 */
	it.each([
		['Clementine leaving the Moon', CLEMENTINE, 'naif-3', 2449477.6, 12000],
		['Hayabusa at Itokawa', HAYABUSA, null, 2453695.0, 60],
		['SLIM', SLIM, 'naif-3', 2460326.1, 60000]
	] as const)(
		'%s: a camera at the frame body sees the trail on its path',
		async (name, id, sys, jd, km) => {
			const far = await view(id, sys, jd);
			report(`${name} (far)`, jd, far.trail, far.days);
			const { world, trail, camera, days } = await view(id, sys, jd, km);
			report(`${name} (camera ${km} km from the frame body)`, jd, trail, days);
			const truth = truthInFrame(world, id, trail.frameKey);
			const proj = projector(camera);
			const naif = Number(trail.frameKey.slice(trail.frameKey.indexOf('-') + 1));
			const radius = trail.frameKey.startsWith('naif-') ? radii.get(naif) : undefined;
			expect.soft(say(worst(checkOnPath(trail, truth, proj))), 'I1').toBe('ok');
			const chords = checkChords(trail, truth, proj);
			note(`${name}: I2 worst measured ${measured(chords)}`);
			expect.soft(say(worst(chords)), 'I2').toBe('ok');
			if (radius) {
				const hit = checkCrossings(trail, truth, [
					{ id: trail.frameKey, center: [0, 0, 0], radiusKm: radius }
				]);
				expect.soft(say(worst(hit)), 'I3').toBe('ok');
			}
			expect.soft(trail.viewScale, 'camera tolerance multiple').toBe(1);
		}
	);

	/**
	 * Rosetta at 67P and Hayabusa2 at Ryugu fly thrusted arcs and hover, where
	 * a fit's energy is noise. The swept span moves with the date: stepped
	 * forward, the oldest drawn date never steps back, and the trail stays
	 * about one turn.
	 */
	it.each([
		['Rosetta at 67P', ROSETTA, 2457490, 2457560],
		['Hayabusa2 at Ryugu', HAYABUSA2, 2458301, 2458335]
	] as const)(
		'%s: the span moves with the date',
		{ timeout: 600_000 },
		async (name, id, from, to) => {
			let last: { frame: string; oldest: number; jd: number } | null = null;
			let back = 0;
			let worstBack = 0;
			let maxTurns = 0;
			let maxDays = 0;
			let maxView = 1;
			let n = 0;
			const frames = new Map<string, number>();
			for (let jd = from; jd <= to; jd += 0.5) {
				const { trail: t } = await openFor(fixed, id, jd, null);
				if (!t || t.verts.length < 2) continue;
				n++;
				frames.set(t.frameKey, (frames.get(t.frameKey) ?? 0) + 1);
				const oldest = t.verts[t.verts.length - 1].jd;
				if (last && last.frame === t.frameKey && oldest < last.oldest - 1e-6) {
					back++;
					worstBack = Math.max(worstBack, last.oldest - oldest);
				}
				last = { frame: t.frameKey, oldest, jd };
				maxTurns = Math.max(maxTurns, turns(t));
				maxDays = Math.max(maxDays, jd - oldest);
				maxView = Math.max(maxView, t.viewScale);
			}
			note(
				`${name}: ${n} dates (${[...frames].map(([f, k]) => `${f} ${k}`).join(', ')}), longest ${maxDays.toFixed(1)} d, most turns ${maxTurns.toFixed(2)}, ` +
					`view scale up to ${maxView}, oldest end stepped back ${back} times (worst ${worstBack.toFixed(2)} d)`
			);
			expect(n, 'dates with a trail').toBeGreaterThan(10);
			expect.soft(back, 'dates whose oldest end moved back').toBe(0);
			expect.soft(maxTurns, 'turns').toBeLessThan(MAX_COARSE_TURNS);
			expect.soft(maxView, 'camera tolerance multiple').toBe(1);
		}
	);
});
